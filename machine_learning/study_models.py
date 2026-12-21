"""Detectors and normal-validation rank calibration for the Phase 4 comparison."""

import numpy as np
from sklearn.ensemble import IsolationForest, RandomForestClassifier
from sklearn.pipeline import Pipeline

from machine_learning.model import (
    IFOREST_PARAMS,
    OPERATION,
    RULE_COLUMNS,
    fit_detectors,
    make_preprocessor,
)

OPERATIONS = ("PAYMENT", "LOAN_ISSUED", "LOAN_REPAID")
CANDIDATES = (
    "global_iforest",
    "per_operation_iforest",
    "random_forest",
    "statistical_rule",
)
ML_CANDIDATES = CANDIDATES[:-1]
CUTOFFS = {"elevated": 95.0, "critical": 99.0}
RF_PARAMS = {
    "n_estimators": 300,
    "max_depth": 10,
    "min_samples_leaf": 12,
    "max_features": "sqrt",
    "class_weight": "balanced_subsample",
    "n_jobs": 1,
}


def fit_candidates(normal, labeled, labels, seed):
    if set(labels) != {0, 1}:
        raise ValueError("Supervised training requires both classes")
    forest, rules = fit_detectors(normal, seed)
    operation_forests = []
    for index in range(3):
        rows = normal[normal[:, OPERATION] == index]
        if len(rows) == 0:
            raise ValueError(f"No normal {OPERATIONS[index]} training records")
        pipeline = Pipeline(
            [
                ("preprocess", make_preprocessor(encode_operation=False)),
                (
                    "detector",
                    IsolationForest(random_state=seed + index, **IFOREST_PARAMS),
                ),
            ]
        )
        operation_forests.append(pipeline.fit(rows))
    supervised = Pipeline(
        [
            ("preprocess", make_preprocessor()),
            ("detector", RandomForestClassifier(random_state=seed, **RF_PARAMS)),
        ]
    )
    supervised.fit(labeled, labels)
    return {
        "global_iforest": {"kind": "global_iforest", "estimator": forest},
        "per_operation_iforest": {
            "kind": "per_operation_iforest",
            "estimator": operation_forests,
        },
        "random_forest": {"kind": "random_forest", "estimator": supervised},
        "statistical_rule": {"kind": "statistical_rule", "estimator": rules},
    }


def raw_scores(candidate, matrix):
    estimator = candidate["estimator"]
    kind = candidate["kind"]
    if kind == "global_iforest":
        return -estimator.decision_function(matrix)
    if kind == "random_forest":
        return estimator.predict_proba(matrix)[:, 1]
    if kind == "statistical_rule":
        limits = estimator[matrix[:, OPERATION].astype(int)]
        return np.nan_to_num(matrix[:, RULE_COLUMNS] / limits, nan=0.0).max(axis=1)
    if kind != "per_operation_iforest":
        raise ValueError(f"Unknown study model {kind}")
    result = np.empty(len(matrix))
    for index, forest in enumerate(estimator):
        rows = matrix[:, OPERATION] == index
        if rows.any():
            result[rows] = -forest.decision_function(matrix[rows])
    return result


def normal_reference(raw, operations, labels):
    references = tuple(
        np.sort(raw[(operations == index) & (labels == 0)]) for index in range(3)
    )
    if any(len(reference) == 0 for reference in references):
        raise ValueError(
            "Calibration requires normal validation data for each operation"
        )
    return references


def rank_scores(raw, operations, references):
    """Count strictly lower normal validation scores within the operation."""
    result = np.empty(len(raw))
    for index, reference in enumerate(references):
        rows = operations == index
        result[rows] = (
            100.0 * np.searchsorted(reference, raw[rows], side="left") / len(reference)
        )
    return result


def calibrated_scores(candidate, matrix):
    return rank_scores(
        raw_scores(candidate, matrix), matrix[:, OPERATION], candidate["references"]
    )
