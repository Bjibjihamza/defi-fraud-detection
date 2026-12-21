"""Load a trusted frozen artifact and score Phase 3 enriched records."""

import argparse
import json
from pathlib import Path

import joblib

from machine_learning.study_models import calibrated_scores
from machine_learning.model import (
    FEATURE_ORDER,
    dependency_versions,
    feature_matrix,
    raw_scores,
    risk_scores,
)


def load_artifact(path):
    artifact = joblib.load(path)
    metadata = artifact["metadata"]
    if (
        metadata["artifact_schema"] not in (1, 2)
        or tuple(metadata["feature_order"]) != FEATURE_ORDER
    ):
        raise ValueError("Model artifact is incompatible with the feature contract")
    current = dependency_versions()
    for dependency in ("numpy", "scipy", "scikit-learn", "joblib"):
        if metadata["dependencies"][dependency] != current[dependency]:
            raise ValueError(
                f"Model artifact requires {dependency}=={metadata['dependencies'][dependency]}"
            )
    return artifact


def predict_records(artifact, records):
    metadata = artifact["metadata"]
    matrix = feature_matrix(records)
    if metadata["artifact_schema"] == 2:
        thresholds = metadata["thresholds"]
        values = calibrated_scores(artifact["candidate"], matrix)
    else:
        thresholds = metadata["thresholds"]["isolation_forest"]
        values = risk_scores(
            raw_scores(artifact, "isolation_forest", matrix), thresholds["scale"]
        )
    result = []
    for value in values:
        if thresholds["critical"] is not None and value >= thresholds["critical"]:
            severity = "CRITICAL"
        elif value >= thresholds["elevated"]:
            severity = "ELEVATED"
        else:
            severity = "NORMAL"
        result.append(
            {
                "risk_score": float(value),
                "severity": severity,
                "model_version": metadata["model_version"],
            }
        )
    return result


def predict(artifact, record):
    """Return a numeric risk indicator, severity, and model version for one upsert."""
    return predict_records(artifact, [record])[0]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact", type=Path, required=True)
    parser.add_argument("--input", type=Path, required=True)
    args = parser.parse_args()
    artifact = load_artifact(args.artifact)
    with args.input.open() as stream:
        records = [json.loads(line) for line in stream if line.strip()]
    for record, prediction in zip(
        records, predict_records(artifact, records), strict=True
    ):
        print(
            json.dumps({"event_id": record["event_id"], **prediction}, allow_nan=False)
        )
