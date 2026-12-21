"""Feature contract, model fit, and frozen score calibration."""

from importlib.metadata import version
from pathlib import Path
from typing import Annotated

import numpy as np
from pydantic import BaseModel, ConfigDict, Field
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import IsolationForest
from sklearn.impute import SimpleImputer
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import FunctionTransformer, OneHotEncoder, RobustScaler

from ingestion.schemas import OPERATION_TYPES

Nonnegative = Annotated[float, Field(ge=0, allow_inf_nan=False)]
Count = Annotated[int, Field(ge=0)]


class FeatureVector(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    amount: Annotated[float, Field(gt=0, allow_inf_nan=False)]
    tx_count_1min: Count
    tx_count_1h: Count
    avg_amount: Nonnegative | None
    amount_ratio: Nonnegative | None
    unique_recipients: Count
    new_recipient: bool
    time_since_last_tx: Nonnegative | None
    active_loans: Count
    operation_type: Annotated[int, Field(ge=0, le=2)]
    history_missing: bool


FEATURE_ORDER = tuple(FeatureVector.model_fields)
NUMERIC = (0, 1, 2, 3, 4, 5, 7, 8)
BOOLEAN = (6, 10)
OPERATION = 9
RULE_COLUMNS = (0, 4, 1, 2)
RULE_FLOORS = (1, 1, 1, 1)
IFOREST_PARAMS = {
    "n_estimators": 200,
    "max_samples": 512,
    "max_features": 1.0,
    "contamination": "auto",
    "bootstrap": False,
    "n_jobs": 1,
}


def dependency_versions():
    return {
        name: version(name)
        for name, _ in (
            line.split("==", 1)
            for line in Path(__file__)
            .with_name("requirements.txt")
            .read_text()
            .splitlines()
        )
    }


def feature_matrix(records):
    values = []
    for record in records:
        if (
            type(record.get("schema_version")) is not int
            or record["schema_version"] != 1
            or record.get("kind") != "upsert"
        ):
            raise ValueError("Expected a schema-v1 enriched upsert")
        vector = FeatureVector.model_validate(record["features"])
        if vector.operation_type != OPERATION_TYPES.get(record.get("operation")):
            raise ValueError("Operation does not match encoded feature")
        values.append([getattr(vector, field) for field in FEATURE_ORDER])
    if not values:
        raise ValueError("No enriched upserts to score")
    return np.asarray(values, dtype=np.float64)


def make_preprocessor(*, encode_operation=True):
    return ColumnTransformer(
        [
            (
                "numeric",
                Pipeline(
                    [
                        (
                            "log1p",
                            FunctionTransformer(
                                np.log1p, feature_names_out="one-to-one"
                            ),
                        ),
                        (
                            "impute",
                            SimpleImputer(
                                strategy="median",
                                add_indicator=True,
                                keep_empty_features=True,
                            ),
                        ),
                        ("scale", RobustScaler()),
                    ]
                ),
                list(NUMERIC),
            ),
            ("bool", "passthrough", list(BOOLEAN)),
        ]
        + (
            [
                (
                    "operation",
                    OneHotEncoder(categories=[[0, 1, 2]], sparse_output=False),
                    [OPERATION],
                )
            ]
            if encode_operation
            else []
        )
    )


def fit_detectors(train, seed):
    forest = Pipeline(
        [
            ("preprocess", make_preprocessor()),
            ("detector", IsolationForest(random_state=seed, **IFOREST_PARAMS)),
        ]
    )
    forest.fit(train)
    rules = []
    for operation in range(3):
        rows = train[train[:, OPERATION] == operation][:, RULE_COLUMNS]
        if len(rows) == 0:
            raise ValueError(f"No training records for operation {operation}")
        column_quantiles = [
            np.quantile(column[np.isfinite(column)], 0.95)
            if np.isfinite(column).any()
            else floor
            for column, floor in zip(rows.T, RULE_FLOORS, strict=True)
        ]
        rules.append(np.maximum(RULE_FLOORS, column_quantiles))
    return forest, np.asarray(rules)


def raw_scores(artifact, name, matrix):
    if name == "isolation_forest":
        return -artifact["forest"].decision_function(matrix)
    limits = artifact["rule_limits"][matrix[:, OPERATION].astype(int)]
    return np.nan_to_num(matrix[:, RULE_COLUMNS] / limits, nan=0.0).max(axis=1)


def risk_scores(raw, scale):
    return np.interp(raw, [scale["raw_p01"], scale["raw_p99"]], [0.0, 100.0])


def calibrate(raw, labels):
    if set(labels) != {0, 1}:
        raise ValueError("Calibration needs normal and anomalous validation rows")
    lower, upper = (float(q) for q in np.quantile(raw, [0.01, 0.99]))
    if lower >= upper:
        raise ValueError("Validation anomalies have insufficient score variation")
    scale = {"raw_p01": lower, "raw_p99": upper}
    risk = risk_scores(raw, scale)
    candidates = []
    positives = sum(labels)
    negatives = len(labels) - positives
    for cutoff in np.unique(risk):
        alert = risk >= cutoff
        tp = int(sum(alert & (labels == 1)))
        fp = int(sum(alert & (labels == 0)))
        recall = tp / positives
        precision = tp / (tp + fp)
        f1 = 2 * tp / (positives + tp + fp)
        candidates.append((float(cutoff), f1, precision, recall, fp / negatives))

    elevated = max(candidates, key=lambda row: (row[1], -row[4], row[0]))
    eligible = [
        row
        for row in candidates
        if row[0] > elevated[0] and row[4] <= 0.02 and row[3] > 0
    ]
    critical = (
        max(eligible, key=lambda row: (row[3], row[2], -row[4], row[0]))
        if eligible
        else None
    )
    return {
        "scale": scale,
        "elevated": elevated[0],
        "critical": critical[0] if critical else None,
        "validation_elevated_f1": float(elevated[1]),
        "validation_critical_fpr": float(critical[4]) if critical else None,
    }
