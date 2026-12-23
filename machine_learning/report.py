"""Build the aggregated evaluation report that the monitoring API serves.

Run it with machine_learning/build_report.sh. It reads the frozen Phase 4 artifacts, never
fits a model, and stops without writing if a checksum, a count or a recorded metric differs
from what it recomputes. The output holds aggregates only, no dataset records.
"""

import argparse
import hashlib
import json
import os
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import joblib
import numpy as np
from sklearn.metrics import average_precision_score, roc_auc_score

from machine_learning.evaluate import metrics
from machine_learning.explain import ForestExplainer, by_feature, column_owners
from machine_learning.model import (
    BOOLEAN,
    FEATURE_ORDER,
    NUMERIC,
    OPERATION,
    feature_matrix,
    raw_scores as original_raw,
    risk_scores,
)
from machine_learning.predict import load_artifact
from machine_learning.study import assessments, frozen_files
from machine_learning.study_models import (
    CANDIDATES,
    CUTOFFS,
    OPERATIONS,
    calibrated_scores,
    rank_scores,
    raw_scores,
)
from machine_learning.train import checksum, read_jsonl, records_and_labels

BINS, CURVE_POINTS, REPEATS = 24, 300, 5
QUANTILES = (0.05, 0.25, 0.5, 0.75, 0.95)
LOGARITHMIC = {"amount", "avg_amount", "amount_ratio", "time_since_last_tx"}
FILES = ("enriched.jsonl", "events.jsonl", "ground_truth.jsonl", "sessions.jsonl")
LABEL_KEYS = {"label", "scenario", "split", "seed"}
IDENTITIES = ("events", "wallets", "contracts", "sessions", "campaign seeds")


def load(path):
    return json.loads(path.read_text())


def same(first, second):
    """Equal structure, with floats equal to rounding error."""
    if isinstance(first, dict):
        return first.keys() == second.keys() and all(same(first[k], second[k]) for k in first)
    if isinstance(first, list):
        return len(first) == len(second) and all(map(same, first, second))
    if isinstance(first, float) and isinstance(second, (int, float)):
        return bool(np.isclose(first, second, rtol=1e-12, atol=1e-12))
    return first == second


class Checks:
    def __init__(self):
        self.items, self.unavailable = [], []

    def skip(self, dimension, title, reason):
        """Name a check that cannot run here. It is never reported as passed."""
        self.unavailable.append({"dimension": dimension, "title": title, "reason": reason})

    def add(self, key, dimension, title, passed, total, source, *, unit, recorded=None, note=None):
        if passed != total:
            raise ValueError(f"Check failed: {title} ({passed} of {total})")
        self.items.append(
            {
                "id": key,
                "dimension": dimension,
                "title": title,
                "passed": int(passed),
                "total": int(total),
                "unit": unit,
                "source": source,
                "evidence": "RECORDED" if recorded else "EXECUTED",
                "checked_at": recorded or now(),
                "note": note,
            }
        )


def now():
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def modified(path):
    time = datetime.fromtimestamp(path.stat().st_mtime, UTC)
    return time.isoformat(timespec="seconds").replace("+00:00", "Z")


class Split:
    def __init__(self, key, name, experiment, directory, manifest, seed):
        self.key, self.name, self.experiment = key, name, experiment
        self.directory, self.manifest, self.seed = directory, manifest, seed
        self.records, self.truth = records_and_labels(directory)
        self.matrix = feature_matrix(self.records)
        self.labels = np.array([row["label"] for row in self.truth])
        self.operations = self.matrix[:, OPERATION].astype(int)

    def identities(self, events, sessions):
        return {
            "events": {row["tx_hash"] + str(row["log_index"]) for row in events},
            "wallets": {row["actor"] for row in events},
            "contracts": {row["contract_address"] for row in events},
            "sessions": {row["session_id"] for row in sessions},
            "campaign seeds": {row["seed"] for row in self.manifest["campaigns"]},
        }

    def describe(self, sessions):
        campaigns = self.manifest["campaigns"]
        return {
            "key": self.key,
            "name": self.name,
            "experiment": self.experiment,
            "events": len(self.records),
            "normal": int((self.labels == 0).sum()),
            "anomalous": int((self.labels == 1).sum()),
            "campaigns": len(campaigns),
            "warmup_events": sum(row["warmup"] for row in campaigns),
            "wallets": len({row["actor"] for row in self.records}),
            "seed": self.seed,
            "operations": {
                operation: {
                    "events": int((self.operations == code).sum()),
                    "anomalous": int(((self.operations == code) & (self.labels == 1)).sum()),
                }
                for code, operation in enumerate(OPERATIONS)
            },
            "scenarios": dict(sorted(self.manifest["scenarios"].items())),
            "context_missing": sum(row["context_missing"] for row in self.records),
            "missing": {
                name: int(np.isnan(self.matrix[:, column]).sum())
                for column, name in enumerate(FEATURE_ORDER)
            },
            "sha256": checksum(self.directory / "enriched.jsonl"),
            "labels_sha256": checksum(self.directory / "ground_truth.jsonl"),
        }


def load_splits(root):
    original, study = root / "phase4-dataset", root / "phase4-study" / "data"
    manifest = load(original / "manifest.json")
    splits = [
        Split(f"original_{key}", name, "ORIGINAL", original / key, manifest["splits"][key],
              manifest["master_seed"])
        for key, name in (("train", "Training"), ("validation", "Validation"), ("test", "Test"))
    ]
    for key, name in (
        ("supervised", "Supervised training"), ("validation", "Validation"), ("test", "Test"),
    ):
        own = load(study / key / "manifest.json")
        splits.append(Split(key, name, "REVISED", study / key, own, own["seed"]))
    return splits


def check_data(root, splits, checks):
    """Cheap checks over the retained files. Generation is not repeated."""
    seen, rows, sessions_total = {name: set() for name in IDENTITIES}, 0, 0
    described = []
    for split in splits:
        events = read_jsonl(split.directory / "events.jsonl")
        sessions = read_jsonl(split.directory / "sessions.jsonl")
        hashes = {row["tx_hash"] for row in events}
        assert len({row["tx_hash"] for row in sessions}) == len(sessions), split.key
        assert {row["tx_hash"] for row in sessions} <= hashes, split.key
        for name, values in split.identities(events, sessions).items():
            assert not seen[name] & values, (split.key, name)
            seen[name] |= values
        counts = Counter(str(value) for value in split.labels)
        operations = Counter(row["operation"] for row in split.records)
        scenarios = Counter(row["scenario"] for row in split.truth)
        assert counts == Counter(split.manifest["labels"]), split.key
        assert operations == Counter(split.manifest["operations"]), split.key
        assert scenarios == Counter(split.manifest["scenarios"]), split.key
        assert sum(c["scored"] for c in split.manifest["campaigns"]) == len(split.records)
        assert not any(LABEL_KEYS & (row.keys() | row["features"].keys()) for row in split.records)
        for row in split.records:
            assert int(row["amount_raw"]) > 0
            assert datetime.fromisoformat(row["block_timestamp"]).tzinfo is not None
        rows += len(split.records)
        sessions_total += len(sessions)
        described.append(split.describe(sessions))
    source = "Retained dataset files and manifests"
    vectors = {"unit": "feature vectors"}
    checks.add("manifest", "Reproducibility", "Rows, classes, operations and scenarios match the manifests",
               len(splits), len(splits), source, unit="splits")
    checks.add("schema", "Validity", "Feature vectors match the strict 11-feature schema", rows, rows, source, **vectors,
               note="Types, ranges, no extra field, and operation code equal to the operation name.")
    checks.add("amounts", "Validity", "Amounts are positive and timestamps carry a time zone", rows, rows, source, unit="events")
    gaps = sum(
        row["features"]["history_missing"] == (row["features"]["avg_amount"] is None)
        and row["features"]["amount"] is not None
        for split in splits for row in split.records
    )
    checks.add("history", "Completeness", "Averages are missing only without same-type history", gaps, rows, source, **vectors,
               note="The imputer fills them with a training median and passes a missing indicator to the model.")
    checks.add("labelled", "Completeness", "Every scored event has exactly one label", sum(len(s.truth) for s in splits), rows,
               source, unit="events")
    checks.add("unique", "Uniqueness", "Event identifiers are unique across all splits", rows, rows, source, unit="scored events")
    checks.add("sessions", "Uniqueness", "At most one session record per transaction", sessions_total, sessions_total,
               source, unit="session records")
    pairs = len(splits) * (len(splits) - 1) // 2
    checks.add("disjoint", "Separation", "No split shares an event, wallet, contract, session or campaign seed with another",
               pairs, pairs, source, unit="split pairs", note="Warm-up events are included.")
    checks.add("labels", "Separation", "No label, scenario, split or seed field in inference records", rows, rows, source, unit="records")

    study = root / "phase4-study"
    compared = matching = 0
    title = "Recorded regenerations are byte-identical to the originals"
    copies = (
        (root / "phase4-dataset", root / "phase4-dataset-reproduced"),
        (root / "phase4-dataset", study / "reproduced-original"),
        (study / "data", study / "reproduced"),
        (study / "frozen", study / "reproduced-frozen"),
    )
    # The documented Phase 4 commands do not create these second copies.
    available = [pair for pair in copies if pair[1].is_dir()]
    for first, second in available:
        for path in sorted(first.rglob("*")):
            if path.is_file():
                compared += 1
                matching += checksum(path) == checksum(second / path.relative_to(first))
    if available:
        checks.add("regeneration", "Reproducibility", title, matching, compared, "Checksums of both retained copies", unit="files",
                   note="The regenerations ran during Phase 4. Only the comparison was repeated.")
    if len(available) < len(copies):
        checks.skip("Reproducibility", title, f"{len(copies) - len(available)} of {len(copies)} regenerated copies are not kept on this installation.")
    recorded = study / "diagnostics" / "diagnostics.json"
    audit = load(recorded)["datasets"]
    verified = sum(item["verified_point_in_time"] for item in audit.values())
    assert verified == rows
    checks.add("point_in_time", "Consistency", "Features equal a recomputation from earlier events only", verified, rows,
               "phase4-study/diagnostics/diagnostics.json", recorded=modified(recorded), **vectors,
               note="Phase 4 audit. It also checked every loan balance. It was not repeated for this report.")
    return described


def edges(values, name):
    top = float(np.nanmax(values))
    if name in LOGARITHMIC:
        return np.expm1(np.linspace(0, np.log1p(top), BINS + 1)).tolist()
    width = int(np.ceil((top + 1) / BINS))
    return [float(width * step) for step in range(int(top) // width + 2)]


def distribution(values, bins):
    present = values[np.isfinite(values)]
    result = {"count": len(values), "missing": len(values) - len(present)}
    if bins is None:
        return result | {"true": int(present.sum())}
    # The last bin is open, so that later values are never dropped.
    counts = np.bincount(np.searchsorted(bins[1:-1], present, side="right"), minlength=len(bins) - 1)
    return result | {
        "quantiles": np.quantile(present, QUANTILES).tolist() if len(present) else None,
        "histogram": counts.tolist(),
    }


def feature_report(splits, live):
    everything = np.concatenate([split.matrix for split in splits] + ([live] if len(live) else []))
    result = {}
    for column, name in enumerate(FEATURE_ORDER):
        if column == OPERATION:
            continue
        bins = None if column in BOOLEAN else edges(everything[:, column], name)
        groups = []
        for split in splits:
            for code, operation in ((None, "ALL"), *enumerate(OPERATIONS)):
                for label in (None, 0, 1):
                    rows = np.ones(len(split.matrix), dtype=bool)
                    if code is not None:
                        rows &= split.operations == code
                    if label is not None:
                        rows &= split.labels == label
                    if rows.any():
                        groups.append(
                            {
                                "split": split.key,
                                "operation": operation,
                                "label": label,
                                **distribution(split.matrix[rows, column], bins),
                            }
                        )
        result[name] = {"logarithmic": name in LOGARITHMIC, "edges": bins, "groups": groups}
    return result


def confusion(labels, scores, cutoff):
    flagged = scores >= cutoff
    tp, fp = int((flagged & (labels == 1)).sum()), int((flagged & (labels == 0)).sum())
    return [int((labels == 0).sum()) - fp, fp, int((labels == 1).sum()) - tp, tp]


def curve(labels, scores):
    """[threshold, tn, fp, fn, tp] at distinct scores. Both curves follow from the counts."""
    distinct = np.unique(scores)
    chosen = np.unique(np.linspace(0, len(distinct) - 1, min(CURVE_POINTS, len(distinct))).round().astype(int))
    return {
        "distinct_scores": len(distinct),
        "points": [[float(value), *confusion(labels, scores, value)] for value in distinct[chosen]],
    }


def evaluation(study, test, candidates, checks):
    recorded = load(study / "results" / "metrics.json")
    assert recorded["test_sha256"] == checksum(test.directory / "enriched.jsonl")
    assert recorded["test_labels_sha256"] == checksum(test.directory / "ground_truth.jsonl")
    results, scores = assessments(test.records, test.matrix, test.labels, test.truth, candidates)
    assert same(results, recorded["models"]), "Recomputed test metrics differ from the record"
    values = sum(len(view) * 2 for model in results.values()
                 for view in ([0], model["by_operation"], model["by_scenario"], model["by_campaign"]))
    checks.add("metrics", "Reproducibility", "Recomputed test metrics equal the recorded results", values, values,
               "phase4-study/results/metrics.json", unit="metric groups",
               note="The unchanged frozen models scored the unchanged test split again.")
    matched = load(study / "diagnostics" / "diagnostics.json")["descriptive_test_roc_recall_at_matched_fpr"]
    models = {}
    for name in CANDIDATES:
        model, risk = results[name], scores[name]
        raw = raw_scores(candidates[name], test.matrix)
        scopes = {}
        for code, scope in ((None, "ALL"), *enumerate(OPERATIONS)):
            rows = test.operations == code if code is not None else np.ones(len(risk), dtype=bool)
            labels, own = test.labels[rows], risk[rows]
            both = len(set(labels)) == 2
            view = model if code is None else model["by_operation"][scope]
            scopes[scope] = {
                "elevated": view["elevated"],
                "critical": view["critical"],
                "roc_auc": float(roc_auc_score(labels, own)) if both else None,
                "curve": curve(labels, own) if both else None,
                "sweep": [[float(cutoff), *confusion(labels, own, cutoff)] for cutoff in np.arange(0, 100.5, 0.5)],
                "histogram": {
                    str(label): np.histogram(own[labels == label], bins=np.linspace(0, 100, 21))[0].tolist()
                    for label in (0, 1)
                },
                "raw_quantiles": {
                    str(label): np.quantile(raw[rows][labels == label], QUANTILES).tolist()
                    if (labels == label).any() else None
                    for label in (0, 1)
                },
            }
            if both:
                assert np.isclose(average_precision_score(labels, own), view["elevated"]["pr_auc_average_precision"])
        models[name] = {
            "scopes": scopes,
            "scenarios": {key: value for key, value in model["by_scenario"].items()},
            "campaign_range": {
                level: {
                    metric: [min(found), max(found)]
                    for metric in ("precision", "recall", "f1", "false_positive_rate", "pr_auc_average_precision")
                    for found in [[c[level][metric] for c in model["by_campaign"].values()]]
                }
                for level in CUTOFFS
            },
            "recall_at_matched_fpr": matched[name],
        }
    return {
        "events": len(test.records),
        "normal": int((test.labels == 0).sum()),
        "anomalous": int((test.labels == 1).sum()),
        "campaigns": recorded["test_campaigns"],
        "test_sha256": recorded["test_sha256"],
        "results_sha256": checksum(study / "results" / "metrics.json"),
        "models": models,
    }, scores


def original_experiment(root, splits, checks):
    test = next(split for split in splits if split.key == "original_test")
    path = root / "phase4-model" / "model.joblib"
    recorded = load(root / "phase4-evaluation" / "metrics.json")
    assert checksum(path) == recorded["artifact_sha256"]
    artifact = load_artifact(path)
    diagnostics = load(root / "phase4-study" / "diagnostics" / "diagnostics.json")
    models = {}
    for name, model in recorded["models"].items():
        limits = artifact["metadata"]["thresholds"][name]
        scores = risk_scores(original_raw(artifact, name, test.matrix), limits["scale"])
        for level in CUTOFFS:
            assert same(metrics(test.labels, scores, limits[level]), model[level]), (name, level)
        for code, operation in enumerate(OPERATIONS):
            rows = test.operations == code
            assert same(metrics(test.labels[rows], scores[rows], limits["elevated"]), model["by_operation"][operation])
        models[name] = {
            "thresholds": model["thresholds"],
            "elevated": model["elevated"],
            "critical": model["critical"],
            "by_operation": model["by_operation"],
        }
    checks.add("original_metrics", "Reproducibility", "Recomputed original test metrics equal the recorded results", 10, 10,
               "phase4-evaluation/metrics.json", unit="metric groups")
    return {
        "model_version": recorded["model_version"],
        "artifact_sha256": recorded["artifact_sha256"],
        "events": recorded["count"],
        "anomalous": recorded["anomalous"],
        "campaigns": recorded["test_campaigns"],
        "models": models,
        "normal_score_ranges": {
            operation: {
                key: {
                    "count": item["count"],
                    "risk_p05_p50_p95": item["risk_p05_p50_p95"],
                    "elevated_flag_rate": item["elevated_flag_rate"],
                }
                for key, item in diagnostics["original_normal_distributions"][operation].items()
            }
            for operation in OPERATIONS
        },
    }


def model_report(root, splits, candidates, metadata, checks):
    study = root / "phase4-study"
    frozen = frozen_files(study / "frozen")
    checks.add("artifact", "Reproducibility", "Frozen model files match their recorded checksums", len(frozen), len(frozen),
               "phase4-study/frozen/freeze.json", unit="files")
    title, listing = "Files of the original experiment are unchanged", study / "original-preserved.sha256"
    if listing.is_file():
        preserved = [line.split(maxsplit=1) for line in listing.read_text().splitlines()]
        intact = sum(checksum(root / name.strip().removeprefix("data/ml/")) == digest for digest, name in preserved)
        checks.add("original_files", "Reproducibility", title, intact, len(preserved),
                   "phase4-study/original-preserved.sha256", unit="files")
    else:
        checks.skip("Reproducibility", title, "No checksum list of the original files is kept on this installation.")
    by_key = {split.key: split for split in splits}
    files = {
        "normal_training": by_key["original_train"].directory / "enriched.jsonl",
        "supervised_training": by_key["supervised"].directory / "enriched.jsonl",
        "supervised_labels": by_key["supervised"].directory / "ground_truth.jsonl",
        "validation": by_key["validation"].directory / "enriched.jsonl",
        "validation_labels": by_key["validation"].directory / "ground_truth.jsonl",
    }
    provenance = metadata["training_provenance"]
    checks.add("provenance", "Reproducibility", "Training and validation files match the checksums stored in the model",
               sum(checksum(path) == provenance[name] for name, path in files.items()), len(provenance),
               "phase4-study/frozen/metadata.json", unit="files")

    pipeline = candidates["random_forest"]["estimator"]
    preprocess, forest = pipeline.named_steps["preprocess"], pipeline.named_steps["detector"]
    fitted = 0
    numeric = {}
    for name, split in (("random_forest", "supervised"), ("global_iforest", "original_train")):
        steps = candidates[name]["estimator"].named_steps["preprocess"].named_transformers_["numeric"].named_steps
        logged = np.log1p(by_key[split].matrix[:, NUMERIC])
        medians = np.nanmedian(logged, axis=0)
        fitted += int(np.allclose(steps["impute"].statistics_, medians, rtol=1e-12))
        if name == "random_forest":
            numeric = dict(zip((FEATURE_ORDER[i] for i in NUMERIC), np.expm1(medians).tolist()))
    checks.add("preprocessing", "Separation", "Imputation medians equal those of the training split alone", fitted, 2,
               "Fitted preprocessors and training splits", unit="pooled preprocessors")

    validation = by_key["validation"]
    results, _ = assessments(validation.records, validation.matrix, validation.labels, validation.truth, candidates)
    assert same(results, load(study / "frozen" / "validation.json")), "Validation metrics differ"
    references = 0
    for name in CANDIDATES:
        raw = raw_scores(candidates[name], validation.matrix)
        for code in range(3):
            own = np.sort(raw[(validation.operations == code) & (validation.labels == 0)])
            references += int(np.allclose(own, candidates[name]["references"][code], rtol=1e-12))
    checks.add("calibration", "Separation", "Score references equal the normal validation events alone", references,
               3 * len(CANDIDATES), "Frozen references and the validation split", unit="reference sets",
               note="The test split has no influence on the score scale or the thresholds.")
    leaves = sum(int(tree.get_n_leaves()) for tree in forest.estimators_)
    return {
        "version": metadata["model_version"],
        "kind": metadata["selected_model"],
        "sha256": frozen["model.joblib"],
        "metadata_sha256": frozen["metadata.json"],
        "frozen_at": modified(study / "frozen" / "model.joblib"),
        "features": list(FEATURE_ORDER),
        "model_columns": len(column_owners(preprocess)),
        "parameters": metadata["parameters"]["random_forest"],
        "isolation_forest_parameters": metadata["parameters"]["isolation_forest"],
        "seed": metadata["parameters"]["seed"],
        "leaves": leaves,
        "preprocessing": metadata["preprocessing"],
        "training_medians": numeric,
        "libraries": {name: metadata["dependencies"][name] for name in ("scikit-learn", "numpy", "scipy", "joblib")},
        "selection_rule": metadata["selection_rule"],
        "score_scale": metadata["score_scale"],
        "thresholds": metadata["thresholds"],
        "calibration": metadata["raw_cutoffs_exclusive"][metadata["selected_model"]],
        "training_provenance": provenance,
        "validation": {name: {level: results[name][level] for level in CUTOFFS} for name in CANDIDATES},
    }


def importance(candidate, test, scores):
    """Two different global measures. Neither is a causal effect."""
    pipeline = candidate["estimator"]
    preprocess, forest = pipeline.named_steps["preprocess"], pipeline.named_steps["detector"]
    impurity = by_feature(forest.feature_importances_, column_owners(preprocess), len(FEATURE_ORDER))
    baseline = average_precision_score(test.labels, scores)
    random = np.random.default_rng(731)
    drops = np.zeros((len(FEATURE_ORDER), REPEATS))
    for column in range(len(FEATURE_ORDER)):
        for repeat in range(REPEATS):
            changed = test.matrix.copy()
            changed[:, column] = random.permutation(changed[:, column])
            # The calibration still uses the true operation, so only the model input changes.
            risk = rank_scores(pipeline.predict_proba(changed)[:, 1], test.matrix[:, OPERATION], candidate["references"])
            drops[column, repeat] = baseline - average_precision_score(test.labels, risk)
    return {
        "baseline_average_precision": float(baseline),
        "repeats": REPEATS,
        "test_events": len(test.labels),
        "features": [
            {
                "feature": name,
                "impurity": float(impurity[column]),
                "permutation_mean": float(drops[column].mean()),
                "permutation_min": float(drops[column].min()),
                "permutation_max": float(drops[column].max()),
            }
            for column, name in enumerate(FEATURE_ORDER)
        ],
    }


def explanations(artifact, validation, live, checks):
    """Attribute the raw output of every stored live prediction."""
    pipeline = artifact["candidate"]["estimator"]
    explainer = ForestExplainer(pipeline.named_steps["preprocess"], pipeline.named_steps["detector"], len(FEATURE_ORDER))
    matrix = live_matrix(live)
    scores = calibrated_scores(artifact["candidate"], matrix)
    agree = int(np.isclose(scores, [row["risk_score"] for row in live], rtol=0, atol=1e-9).sum())
    checks.add("live_scores", "Consistency", "Frozen model reproduces every stored live score", agree, len(live),
               "Stored model inputs and scores, read-only", unit="live predictions")
    raw = raw_scores(artifact["candidate"], matrix)
    operations = matrix[:, OPERATION].astype(int)
    items, backgrounds, largest = {}, {}, 0.0
    for code, operation in enumerate(OPERATIONS):
        background = validation.matrix[(validation.operations == code) & (validation.labels == 0)]
        rows = np.flatnonzero(operations == code)
        contributions, base = explainer.explain(matrix[rows], background)
        backgrounds[operation] = {"events": len(background), "mean_output": base}
        assert np.isclose(base, pipeline.predict_proba(background)[:, 1].mean(), atol=1e-9)
        error = np.abs(contributions.sum(axis=1) + base - raw[rows])
        largest = max(largest, float(error.max(initial=0)))
        for row, values in zip(rows, contributions):
            record = live[row]
            items[f"{record['event_id']}@{record['revision']}"] = {
                "risk_score": record["risk_score"],
                "features": record["features"],
                "raw_output": float(raw[row]),
                "contributions": dict(zip(FEATURE_ORDER, values.tolist())),
            }
    assert largest < 1e-9, largest
    checks.add("additivity", "Consistency", "Contributions add up to the raw model output", len(items), len(live),
               "Exact Shapley values for the frozen trees", unit="live predictions",
               note=f"Largest difference {largest:.1e}.")
    return {"backgrounds": backgrounds, "largest_additivity_error": largest, "events": len(items)}, items


def live_matrix(live):
    codes = {code: name for code, name in enumerate(OPERATIONS)}
    return feature_matrix(
        [
            {"schema_version": 1, "kind": "upsert", "operation": codes[row["features"]["operation_type"]],
             "features": row["features"]}
            for row in live
        ]
    )


def write(path, payload):
    draft = path.with_suffix(".tmp")
    draft.write_text(json.dumps(payload, separators=(",", ":"), allow_nan=False) + "\n")
    os.replace(draft, path)


def build(root, live, output):
    study, checks = root / "phase4-study", Checks()
    splits = load_splits(root)
    by_key = {split.key: split for split in splits}
    datasets = check_data(root, splits, checks)
    artifact = load_artifact(study / "frozen" / "model.joblib")
    metadata = artifact["metadata"]
    assert metadata == load(study / "frozen" / "metadata.json")
    candidates = joblib.load(study / "frozen" / "comparison.joblib")
    model = model_report(root, splits, candidates, metadata, checks)
    live = [row for row in live if row["model_version"] == metadata["model_version"]]
    results, scores = evaluation(study, by_key["test"], candidates, checks)
    selected = metadata["selected_model"]
    assert np.array_equal(calibrated_scores(artifact["candidate"], by_key["test"].matrix), scores[selected])
    original = original_experiment(root, splits, checks)
    attribution, items = explanations(artifact, by_key["validation"], live, checks) if live else (None, {})
    shuffled = load(root / "phase4-evaluation" / "leakage_audit.json")
    report = {
        "schema_version": 1,
        "generated_at": now(),
        "model": model,
        "datasets": datasets,
        "evaluation": results,
        "original": original | {"label_shuffle": shuffled["label_shuffle_ap"]},
        "features": feature_report(splits, live_matrix(live) if live else np.empty((0, len(FEATURE_ORDER)))),
        "importance": importance(candidates[selected], by_key["test"], scores[selected]),
        "attribution": attribution,
        "earlier_live_sample": {
            operation: {"events": item["live_count"], "severities": item["live_severity"]}
            for operation, item in load(study / "diagnostics" / "diagnostics.json")["live_shift_by_operation"].items()
        },
        "checks": checks.items,
        "unavailable_checks": checks.unavailable,
    }
    write(output / "explanations.json", {
        "schema_version": 1, "generated_at": report["generated_at"], "model_version": metadata["model_version"], "items": items,
    })
    # The report names the exact explanations it was built with, and then its own content.
    report["explanations_sha256"] = checksum(output / "explanations.json")
    digest = hashlib.sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()
    write(output / "report.json", report | {"report_sha256": digest})
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = build(args.root, [json.loads(line) for line in sys.stdin if line.strip()], args.output)
    for item in report["checks"]:
        print(f"{item['passed']:>6} / {item['total']:<6} {item['evidence']:<8} {item['title']}")
    for item in report["unavailable_checks"]:
        print(f"{'not available':<24} {item['title']}. {item['reason']}")
    attribution = report["attribution"]
    print(f"Report built {report['generated_at']} with {attribution['events'] if attribution else 0} event explanations.")
