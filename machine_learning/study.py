"""Fit and select on fresh validation campaigns, then evaluate frozen candidates."""

import argparse
import hashlib
import json
from pathlib import Path

import joblib
import matplotlib.pyplot as plt
import numpy as np
from sklearn.metrics import precision_recall_curve

from machine_learning.evaluate import metrics
from machine_learning.model import (
    FEATURE_ORDER,
    IFOREST_PARAMS,
    OPERATION,
    dependency_versions,
    feature_matrix,
)
from machine_learning.predict import load_artifact
from machine_learning.study_models import (
    CANDIDATES,
    CUTOFFS,
    ML_CANDIDATES,
    OPERATIONS,
    RF_PARAMS,
    calibrated_scores,
    fit_candidates,
    normal_reference,
    raw_scores,
)
from machine_learning.train import checksum, read_jsonl, records_and_labels


def dump(path, payload):
    path.write_text(json.dumps(payload, indent=2, allow_nan=False) + "\n")


def assessments(records, matrix, labels, truth, candidates):
    groups = {
        "operation": np.asarray([row["operation"] for row in records]),
        "scenario": np.asarray([row["scenario"] for row in truth]),
        "campaign": np.asarray([row["contract_address"] for row in records]),
    }
    scores = {
        name: calibrated_scores(candidate, matrix)
        for name, candidate in candidates.items()
    }
    results = {}
    for name, risk in scores.items():
        result = {
            level: metrics(labels, risk, cutoff) for level, cutoff in CUTOFFS.items()
        }
        for group, values in groups.items():
            result[f"by_{group}"] = {}
            for value in sorted(set(values)):
                mask = values == value
                result[f"by_{group}"][str(value)] = {
                    level: metrics(labels[mask], risk[mask], cutoff)
                    for level, cutoff in CUTOFFS.items()
                }
        results[name] = result
    return results, scores


def assert_disjoint(*splits):
    identity_sets = {key: set() for key in ("event_id", "actor", "contract_address")}
    for split in splits:
        for key, prior in identity_sets.items():
            observed = {record[key] for record in split}
            if prior.intersection(observed):
                raise ValueError(f"Campaign splits overlap on {key}")
            prior.update(observed)


def frozen_files(directory):
    expected = json.loads((directory / "freeze.json").read_text())
    for name, digest in expected.items():
        if checksum(directory / name) != digest:
            raise ValueError(f"Frozen artifact changed: {name}")
    return expected


def fit(original, data, output, seed):
    if (data / "test").exists():
        raise ValueError("Fit from a study directory with the test split held back")
    normal = read_jsonl(original / "train" / "enriched.jsonl")
    labeled, supervised_truth = records_and_labels(data / "supervised")
    validation, truth = records_and_labels(data / "validation")
    assert_disjoint(normal, labeled, validation)
    normal_labels = read_jsonl(original / "train" / "ground_truth.jsonl")
    if (
        len(normal_labels) != len(normal)
        or {row["event_id"] for row in normal_labels}
        != {row["event_id"] for row in normal}
        or any(row["label"] != 0 for row in normal_labels)
    ):
        raise ValueError("Unsupervised fit requires a normal-only training split")
    candidates = fit_candidates(
        feature_matrix(normal),
        feature_matrix(labeled),
        np.array([row["label"] for row in supervised_truth]),
        seed,
    )
    matrix = feature_matrix(validation)
    labels = np.array([row["label"] for row in truth])
    for candidate in candidates.values():
        candidate["references"] = normal_reference(
            raw_scores(candidate, matrix), matrix[:, OPERATION], labels
        )
    results, _ = assessments(validation, matrix, labels, truth, candidates)
    for result in results.values():
        for view in (result, *result["by_operation"].values()):
            assert view["elevated"]["false_positive_rate"] <= 0.05
            assert view["critical"]["false_positive_rate"] <= 0.01

    def merit(name):
        return (
            results[name]["elevated"]["recall"],
            results[name]["critical"]["recall"],
            results[name]["elevated"]["pr_auc_average_precision"],
        )

    selected = max(ML_CANDIDATES, key=merit)
    source_files = {
        "normal_training": original / "train" / "enriched.jsonl",
        "supervised_training": data / "supervised" / "enriched.jsonl",
        "supervised_labels": data / "supervised" / "ground_truth.jsonl",
        "validation": data / "validation" / "enriched.jsonl",
        "validation_labels": data / "validation" / "ground_truth.jsonl",
    }
    raw_cutoffs = {}
    for name, candidate in candidates.items():
        raw_cutoffs[name] = {}
        for operation, reference in zip(
            OPERATIONS, candidate["references"], strict=True
        ):
            raw_cutoffs[name][operation] = {
                "validation_normals": len(reference),
                **{
                    level: float(
                        reference[(int(risk) * len(reference) + 99) // 100 - 1]
                    )
                    for level, risk in CUTOFFS.items()
                },
            }

    metadata = {
        "artifact_schema": 2,
        "feature_order": list(FEATURE_ORDER),
        "selected_model": selected,
        "selection_rule": "highest ML validation recall at elevated, then critical recall, then AP",
        "thresholds": CUTOFFS,
        "score_scale": "100 times fraction of same-operation validation normals strictly below raw score",
        "raw_cutoffs_exclusive": raw_cutoffs,
        "dependencies": dependency_versions(),
        "parameters": {
            "isolation_forest": IFOREST_PARAMS,
            "random_forest": RF_PARAMS,
            "seed": seed,
        },
        "training_provenance": {
            name: checksum(path) for name, path in source_files.items()
        },
        "preprocessing": {
            "numeric": "log1p, median imputation with indicators, robust scaling fitted on each detector training data",
            "operation": "one hot for pooled estimators, routing only for the operation-specific estimators",
            "booleans": "pass through",
        },
        "fit_campaign_addresses": sorted(
            {
                record["contract_address"]
                for split in (normal, labeled, validation)
                for record in split
            }
        ),
    }
    signature = hashlib.sha256(
        json.dumps(metadata, sort_keys=True).encode()
    ).hexdigest()[:12]
    metadata["model_version"] = f"{selected}-v2-{signature}"
    output.mkdir(parents=True, exist_ok=False)
    joblib.dump(
        {"metadata": metadata, "candidate": candidates[selected]},
        output / "model.joblib",
        compress=3,
    )
    joblib.dump(candidates, output / "comparison.joblib", compress=3)
    dump(output / "metadata.json", metadata)
    dump(output / "validation.json", results)
    dump(
        output / "freeze.json",
        {
            name: checksum(output / name)
            for name in (
                "model.joblib",
                "comparison.joblib",
                "metadata.json",
                "validation.json",
            )
        },
    )
    return metadata, results


def plots(output, labels, results, scores):
    fig, ax = plt.subplots(figsize=(7, 4.5), layout="constrained")
    ax.axhline(labels.mean(), color="grey", linestyle="--", label="Positive fraction")
    for name in CANDIDATES:
        precision, recall, _ = precision_recall_curve(labels, scores[name])
        average_precision = results[name]["elevated"]["pr_auc_average_precision"]
        ax.step(
            recall,
            precision,
            where="post",
            label=f"{name.replace('_', ' ')} · AP {average_precision:.3f}",
        )
    ax.set(
        xlabel="Recall",
        ylabel="Precision",
        xlim=(0, 1),
        ylim=(0, 1.02),
        title="Phase 4 improvement study · fresh synthetic test",
    )
    ax.legend()
    fig.savefig(output / "precision_recall.png", dpi=170)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(7.5, 4.5), layout="constrained")
    for name in CANDIDATES:
        points = [results[name][level] for level in ("critical", "elevated")]
        ax.plot(
            [100 * p["false_positive_rate"] for p in points],
            [100 * p["recall"] for p in points],
            marker="o",
            label=name.replace("_", " "),
        )
    for target in (1, 5):
        ax.axvline(target, linestyle=":", color="grey")
    ax.set(
        xlabel="Test false-positive rate (%)",
        ylabel="Test recall (%)",
        title="Frozen critical and elevated operating points",
    )
    ax.legend()
    fig.savefig(output / "operating_points.png", dpi=170)
    plt.close(fig)


def test(data, frozen, output):
    expected = frozen_files(frozen)
    artifact = load_artifact(frozen / "model.joblib")
    metadata = artifact["metadata"]
    candidates = joblib.load(frozen / "comparison.joblib")
    records, truth = records_and_labels(data / "test")
    campaigns = {record["contract_address"] for record in records}
    test_hash = checksum(data / "test" / "enriched.jsonl")
    if (
        campaigns.intersection(metadata["fit_campaign_addresses"])
        or test_hash in metadata["training_provenance"].values()
    ):
        raise ValueError("Test records overlap fitting or calibration campaigns")
    labels = np.asarray([row["label"] for row in truth])
    if set(labels) != {0, 1}:
        raise ValueError("Test campaigns need both classes")
    matrix = feature_matrix(records)
    results, scores = assessments(records, matrix, labels, truth, candidates)
    assert np.array_equal(
        calibrated_scores(artifact["candidate"], matrix),
        scores[metadata["selected_model"]],
    )
    output.mkdir(parents=True, exist_ok=False)
    dump(
        output / "metrics.json",
        {
            "selected_model": metadata["selected_model"],
            "model_version": metadata["model_version"],
            "test_sha256": test_hash,
            "test_labels_sha256": checksum(data / "test" / "ground_truth.jsonl"),
            "frozen_sha256": expected,
            "test_campaigns": len(campaigns),
            "models": results,
        },
    )
    plots(output, labels, results, scores)
    assert frozen_files(frozen) == expected
    return metadata, results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    fit_parser = sub.add_parser("fit")
    fit_parser.add_argument("--original", type=Path, required=True)
    fit_parser.add_argument("--seed", type=int, default=731)
    test_parser = sub.add_parser("test")
    test_parser.add_argument("--frozen", type=Path, required=True)
    for arguments in (fit_parser, test_parser):
        arguments.add_argument("--data", type=Path, required=True)
        arguments.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    metadata, results = (
        fit(args.original, args.data, args.output, args.seed)
        if args.command == "fit"
        else test(args.data, args.frozen, args.output)
    )
    print(
        json.dumps(
            {
                "selected": metadata["selected_model"],
                "version": metadata["model_version"],
                "models": {
                    name: {level: result[level] for level in CUTOFFS}
                    for name, result in results.items()
                },
            },
            indent=2,
        )
    )
