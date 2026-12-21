"""Audit dataset isolation, explain the original operating point, and inspect live shift."""

import argparse
from collections import Counter, defaultdict
from datetime import datetime
import json
from pathlib import Path

import joblib
import numpy as np
from sklearn.metrics import roc_curve

from ingestion.schemas import OnchainEvent, Session
from machine_learning.model import (
    FEATURE_ORDER,
    raw_scores,
    risk_scores,
    feature_matrix,
)
from machine_learning.predict import load_artifact, predict_records
from machine_learning.study import dump, frozen_files
from machine_learning.study_models import OPERATIONS, calibrated_scores
from machine_learning.train import read_jsonl, records_and_labels
from processing.feature_engineering import calculate_features


def summary(records, fields=FEATURE_ORDER):
    result = {}
    for field in fields:
        values = [row["features"][field] for row in records]
        observed = [value for value in values if value is not None]
        result[field] = {
            "missing_count": len(values) - len(observed),
            "p05_p50_p95": np.quantile(
                np.asarray(observed, dtype=float), [0.05, 0.5, 0.95]
            ).tolist()
            if observed
            else None,
        }
        if observed and type(observed[0]) is bool:
            result[field]["true_fraction"] = float(np.mean(observed))
    return result


def audit_splits(directories):
    seen = defaultdict(set)
    findings = {}
    for name, directory in directories.items():
        records, truth = records_and_labels(directory)
        events = list(
            map(OnchainEvent.model_validate, read_jsonl(directory / "events.jsonl"))
        )
        sessions = list(
            map(Session.model_validate, read_jsonl(directory / "sessions.jsonl"))
        )
        raw_ids = {event.event_id for event in events}
        session_hashes = {session.tx_hash for session in sessions}
        assert len(raw_ids) == len(events) and len(session_hashes) == len(sessions)
        assert session_hashes.issubset({event.tx_hash for event in events})
        identities = {
            "events": raw_ids,
            "wallets": {event.actor for event in events},
            "deployments": {event.contract_address for event in events},
            "sessions": {session.session_id for session in sessions},
        }
        for group, identifiers in identities.items():
            assert seen[group].isdisjoint(identifiers), (name, group)
            seen[group].update(identifiers)
        indexed = {row["event_id"]: row for row in records}
        history, loans = defaultdict(list), defaultdict(dict)
        for event in events:
            scope = (event.contract_address, event.actor)
            row = event.model_dump() | {
                "block_timestamp": datetime.fromisoformat(event.block_timestamp)
            }
            if event.event_id in indexed:
                enriched = indexed.pop(event.event_id)
                assert not {"label", "scenario", "split", "seed"}.intersection(enriched)
                assert (
                    calculate_features(row, history[scope], len(loans[scope]), 18)
                    == enriched["features"]
                )
            if event.operation == "LOAN_ISSUED":
                loans[scope][event.loan_id] = int(event.amount_raw)
            if event.operation == "LOAN_REPAID":
                remaining = int(event.remaining_debt_raw)
                assert loans[scope][event.loan_id] - int(event.amount_raw) == remaining
                if remaining:
                    loans[scope][event.loan_id] = remaining
                else:
                    del loans[scope][event.loan_id]
            history[scope].append(row)
        assert not indexed
        findings[name] = {
            "scored": len(records),
            "verified_point_in_time": len(records),
            "warmup": len(events) - len(records),
            "labels": dict(Counter(str(row["label"]) for row in truth)),
            "campaigns": len(identities["deployments"]),
        }
    return findings


def diagnose(original, original_model, data, frozen, live_path, output):
    frozen_files(frozen)
    audit = audit_splits(
        {
            "original_train": original / "train",
            "original_validation": original / "validation",
            "original_test": original / "test",
            "supervised": data / "supervised",
            "validation": data / "validation",
            "test": data / "test",
        }
    )
    legacy = load_artifact(original_model)
    normal_train = read_jsonl(original / "train" / "enriched.jsonl")
    old_test, old_truth = records_and_labels(original / "test")
    threshold = legacy["metadata"]["thresholds"]["isolation_forest"]
    normals = [
        row
        for row, truth in zip(old_test, old_truth, strict=True)
        if truth["label"] == 0
    ]
    operation_scores = {}
    for operation in OPERATIONS:
        operation_scores[operation] = {}
        for label, group in (
            ("normal_training", normal_train),
            ("normal_original_test", normals),
        ):
            rows = [row for row in group if row["operation"] == operation]
            raw = raw_scores(legacy, "isolation_forest", feature_matrix(rows))
            risk = risk_scores(raw, threshold["scale"])
            operation_scores[operation][label] = {
                "count": len(rows),
                "raw_p05_p50_p95": np.quantile(raw, [0.05, 0.5, 0.95]).tolist(),
                "risk_p05_p50_p95": np.quantile(risk, [0.05, 0.5, 0.95]).tolist(),
                "elevated_flag_rate": float(np.mean(risk >= threshold["elevated"])),
                "features": summary(rows),
            }

    live = read_jsonl(live_path)
    if (
        len(live) != 43
        or len({row["event_id"] for row in live}) != 43
        or any(row["chain_id"] != 31337 for row in live)
    ):
        raise ValueError("Expected the 43 distinct local-chain reference records")
    synthetic, truth = records_and_labels(data / "test")
    matrix = feature_matrix(synthetic)
    y_test = [row["label"] for row in truth]
    overlap = {}
    for scenario, operation, field in (
        ("S2", "PAYMENT", "amount"),
        ("S3", "PAYMENT", "tx_count_1min"),
        ("S4", "PAYMENT", "new_recipient"),
        ("S6", "LOAN_ISSUED", "active_loans"),
    ):
        paired = [
            (row["features"][field], label)
            for row, label in zip(synthetic, truth, strict=True)
            if row["operation"] == operation
        ]
        normal = [value for value, label in paired if label["label"] == 0]
        anomalous = [value for value, label in paired if label["scenario"] == scenario]
        overlap[scenario] = {
            "feature": field,
            "normal_p10_p90": np.quantile(
                np.asarray(normal, dtype=float), [0.1, 0.9]
            ).tolist(),
            "scenario_p10_p90": np.quantile(
                np.asarray(anomalous, dtype=float), [0.1, 0.9]
            ).tolist(),
        }
        if type(normal[0]) is bool:
            overlap[scenario]["normal_true_fraction"] = float(np.mean(normal))
            overlap[scenario]["scenario_true_fraction"] = float(np.mean(anomalous))
    matched = {}
    for name, candidate in joblib.load(frozen / "comparison.joblib").items():
        fpr, recall, _ = roc_curve(
            y_test, calibrated_scores(candidate, matrix), drop_intermediate=False
        )
        matched[name] = {
            "at_1_percent": float(np.interp(0.01, fpr, recall)),
            "at_5_percent": float(np.interp(0.05, fpr, recall)),
        }
    artifact = load_artifact(frozen / "model.joblib")
    predictions = predict_records(artifact, live)
    assert predictions == predict_records(load_artifact(frozen / "model.joblib"), live)
    shift = {}
    for operation in OPERATIONS:
        observed = [row for row in live if row["operation"] == operation]
        reference = [row for row in synthetic if row["operation"] == operation]
        grouped = list(zip(observed, predict_records(artifact, observed), strict=True))
        assert [p for _, p in grouped] == [
            p
            for row, p in zip(live, predictions, strict=True)
            if row["operation"] == operation
        ]
        shift[operation] = {
            "synthetic_count": len(reference),
            "live_count": len(observed),
            "synthetic_features": summary(reference),
            "live_features": summary(observed),
            "live_severity": dict(Counter(item["severity"] for _, item in grouped)),
        }
    output.mkdir(parents=True, exist_ok=False)
    dump(
        output / "diagnostics.json",
        {
            "datasets": audit,
            "original_normal_distributions": operation_scores,
            "live_shift_by_operation": shift,
            "live_is_unlabeled": True,
            "descriptive_test_roc_recall_at_matched_fpr": matched,
            "heldout_behavior_overlap": overlap,
        },
    )
    with (output / "live_predictions.jsonl").open("x") as stream:
        for record, prediction in zip(live, predictions, strict=True):
            stream.write(
                json.dumps(
                    {"event_id": record["event_id"], **prediction}, allow_nan=False
                )
                + "\n"
            )
    return audit, operation_scores, shift


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("original", "original-model", "data", "frozen", "live", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    audit, original, shift = diagnose(
        args.original,
        args.original_model,
        args.data,
        args.frozen,
        args.live,
        args.output,
    )
    print(
        json.dumps(
            {
                "datasets": audit,
                "original_normals_by_operation": {
                    operation: {
                        "training_flag_rate": value["normal_training"][
                            "elevated_flag_rate"
                        ],
                        "test_flag_rate": value["normal_original_test"][
                            "elevated_flag_rate"
                        ],
                        "test_median_risk": value["normal_original_test"][
                            "risk_p05_p50_p95"
                        ][1],
                    }
                    for operation, value in original.items()
                },
                "live": {
                    operation: {
                        "records": info["live_count"],
                        "severity": info["live_severity"],
                    }
                    for operation, info in shift.items()
                },
            },
            indent=2,
        )
    )
