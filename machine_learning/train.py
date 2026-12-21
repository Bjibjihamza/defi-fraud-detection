"""Fit on clean training features and calibrate exclusively on validation labels."""

import argparse
import hashlib
import json
import platform
from pathlib import Path

import joblib
import numpy as np

from machine_learning.model import (
    FEATURE_ORDER,
    IFOREST_PARAMS,
    RULE_COLUMNS,
    calibrate,
    dependency_versions,
    feature_matrix,
    fit_detectors,
    raw_scores,
)

MODELS = ("isolation_forest", "statistical_rule")


def read_jsonl(path):
    with path.open() as stream:
        return [json.loads(line) for line in stream if line.strip()]


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def records_and_labels(directory):
    records = read_jsonl(directory / "enriched.jsonl")
    labels = read_jsonl(directory / "ground_truth.jsonl")
    by_id = {row["event_id"]: row for row in labels}
    ids = {record["event_id"] for record in records}
    if len(ids) != len(records) or len(by_id) != len(labels) or ids != set(by_id):
        raise ValueError("Expected one unique evaluation label per enriched event")
    ordered = [by_id[record["event_id"]] for record in records]
    if any(
        type(row["label"]) is not int or row["label"] not in (0, 1) for row in ordered
    ):
        raise ValueError("Evaluation labels must be binary integers")
    return records, ordered


def train(dataset, output, seed=731):
    train_path = dataset / "train" / "enriched.jsonl"
    train_records = read_jsonl(train_path)
    validation, validation_labels = records_and_labels(dataset / "validation")
    train_campaigns = {record["contract_address"] for record in train_records}
    validation_campaigns = {record["contract_address"] for record in validation}
    if train_campaigns & validation_campaigns:
        raise ValueError("Training and validation campaigns overlap")
    if len({row["event_id"] for row in train_records}) != len(train_records):
        raise ValueError("Duplicate training event IDs")
    train_matrix = feature_matrix(train_records)
    validation_matrix = feature_matrix(validation)
    labels = np.asarray([row["label"] for row in validation_labels])
    forest, limits = fit_detectors(train_matrix, seed)
    artifact = {"forest": forest, "rule_limits": limits}
    fitted = forest.named_steps["preprocess"].named_transformers_["numeric"]
    metadata = {
        "artifact_schema": 1,
        "feature_order": list(FEATURE_ORDER),
        "python": platform.python_version(),
        "dependencies": dependency_versions(),
        "isolation_forest": IFOREST_PARAMS
        | {"random_state": seed, "raw_score": "-decision_function"},
        "baseline": {
            "method": "maximum ratio to operation-specific training 95th percentile",
            "columns": [FEATURE_ORDER[index] for index in RULE_COLUMNS],
            "limits": limits.tolist(),
        },
        "preprocessing": {
            "numeric": [
                "log1p",
                "training median imputation with missing indicators",
                "robust scaling",
            ],
            "operation": "fixed one-hot categories 0, 1, 2",
            "booleans": "pass through",
            "log_medians": fitted.named_steps["impute"].statistics_.tolist(),
            "robust_center": fitted.named_steps["scale"].center_.tolist(),
            "robust_scale": fitted.named_steps["scale"].scale_.tolist(),
        },
        "fit_provenance": {
            "training_rows": len(train_records),
            "validation_rows": len(validation),
            "training_sha256": checksum(train_path),
            "validation_sha256": checksum(dataset / "validation" / "enriched.jsonl"),
            "validation_labels_sha256": checksum(
                dataset / "validation" / "ground_truth.jsonl"
            ),
            "campaign_addresses": sorted(train_campaigns | validation_campaigns),
        },
        "thresholds": {
            name: calibrate(raw_scores(artifact, name, validation_matrix), labels)
            for name in MODELS
        },
    }
    version_hash = hashlib.sha256(
        json.dumps(metadata, sort_keys=True).encode()
    ).hexdigest()[:12]
    metadata["model_version"] = f"iforest-v1-{version_hash}"
    artifact["metadata"] = metadata
    output.mkdir(parents=True, exist_ok=False)
    joblib.dump(artifact, output / "model.joblib", compress=3)
    (output / "metadata.json").write_text(
        json.dumps(metadata, indent=2, allow_nan=False) + "\n"
    )
    return metadata


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=731)
    args = parser.parse_args()
    metadata = train(args.dataset, args.output, args.seed)
    print(
        json.dumps(
            {
                "model_version": metadata["model_version"],
                "thresholds": metadata["thresholds"],
            },
            indent=2,
        )
    )
