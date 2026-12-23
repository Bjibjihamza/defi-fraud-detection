"""Check the report builder and the attribution. Run in the Phase 4 study image."""

import json
import unittest
from itertools import combinations
from math import factorial
from pathlib import Path

import joblib
import numpy as np
from sklearn.ensemble import RandomForestClassifier

from machine_learning.explain import ForestExplainer, column_owners
from machine_learning.model import FEATURE_ORDER, OPERATION, feature_matrix, make_preprocessor
from machine_learning.report import Checks, distribution, same
from machine_learning.study_models import CANDIDATES, raw_scores
from machine_learning.train import read_jsonl

ROOT = Path("data/ml")
REPORT = ROOT / "phase6.6" / "report.json"


def example(rows, seed):
    random = np.random.default_rng(seed)
    matrix = np.column_stack(
        [
            random.lognormal(4, 1, rows),
            random.integers(0, 5, rows),
            random.integers(0, 20, rows),
            random.lognormal(4, 1, rows),
            random.lognormal(0, 1, rows),
            random.integers(0, 6, rows),
            random.integers(0, 2, rows),
            random.lognormal(5, 1, rows),
            random.integers(0, 4, rows),
            random.integers(0, 3, rows),
            random.integers(0, 2, rows),
        ]
    ).astype(float)
    missing = matrix[:, 10] == 1
    matrix[missing, 3] = matrix[missing, 4] = np.nan
    labels = (matrix[:, 1] + 2 * matrix[:, 6] + (matrix[:, 9] == 1) + random.normal(0, 1, rows) > 4).astype(int)
    return matrix, labels


def by_definition(output, event, background):
    """Average weighted gain of each input over all 2,048 coalitions, without tree shortcuts."""
    size = len(FEATURE_ORDER)
    masks = np.arange(2**size)
    member = (masks[:, None] >> np.arange(size)) & 1 == 1
    value = np.mean([output(np.where(member, event, other)) for other in background], axis=0)
    expected = np.zeros(size)
    for feature in range(size):
        others = [i for i in range(size) if i != feature]
        for count in range(size):
            weight = factorial(count) * factorial(size - count - 1) / factorial(size)
            for chosen in combinations(others, count):
                mask = sum(1 << i for i in chosen)
                expected[feature] += weight * (value[mask | 1 << feature] - value[mask])
    return expected


class Attribution(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.matrix, labels = example(400, 1)
        cls.preprocess = make_preprocessor().fit(cls.matrix)
        cls.forest = RandomForestClassifier(
            n_estimators=6, max_depth=6, min_samples_leaf=3, class_weight="balanced_subsample", random_state=2
        ).fit(cls.preprocess.transform(cls.matrix), labels)

    def output(self, matrix):
        return self.forest.predict_proba(self.preprocess.transform(matrix))[:, 1]

    def test_equals_shapley_values_by_definition(self):
        event, background = self.matrix[7], self.matrix[100:108]
        expected = by_definition(self.output, event, background)
        found, base = ForestExplainer(self.preprocess, self.forest, 11).explain(event[None], background)
        np.testing.assert_allclose(found[0], expected, atol=1e-12)
        self.assertAlmostEqual(base, self.output(background).mean(), places=12)

    def test_is_additive_and_gives_unused_differences_nothing(self):
        background = self.matrix[self.matrix[:, OPERATION] == 1]
        events = background[:10]
        found, base = ForestExplainer(self.preprocess, self.forest, 11).explain(events, background)
        np.testing.assert_allclose(found.sum(axis=1) + base, self.output(events), atol=1e-12)
        np.testing.assert_allclose(found[:, OPERATION], 0, atol=1e-15)

    def test_every_column_belongs_to_its_original_feature(self):
        owners = column_owners(self.preprocess)
        self.assertEqual(len(owners), self.preprocess.transform(self.matrix[:1]).shape[1])
        self.assertEqual(owners.count(OPERATION), 3)
        self.assertEqual(owners.count(3), 2)  # The value and its missing indicator.


@unittest.skipUnless(REPORT.is_file(), "The report has not been built")
class FrozenForest(unittest.TestCase):
    def test_equals_the_definition_for_live_events(self):
        """One live event per operation, against six validation normals of that operation."""
        study = ROOT / "phase4-study"
        pipeline = joblib.load(study / "frozen" / "model.joblib")["candidate"]["estimator"]
        explainer = ForestExplainer(*pipeline.named_steps.values(), len(FEATURE_ORDER))
        labels = {row["event_id"]: row["label"] for row in read_jsonl(study / "data/validation/ground_truth.jsonl")}
        normal = [row for row in read_jsonl(study / "data/validation/enriched.jsonl") if labels[row["event_id"]] == 0]
        items = json.loads((REPORT.parent / "explanations.json").read_text())["items"].values()
        largest = 0
        for code, operation in enumerate(("PAYMENT", "LOAN_ISSUED", "LOAN_REPAID")):
            background = feature_matrix([row for row in normal if row["operation"] == operation][:6])
            features = next(item["features"] for item in items if item["features"]["operation_type"] == code)
            event = np.array([np.nan if features[name] is None else float(features[name]) for name in FEATURE_ORDER])
            expected = by_definition(lambda matrix: pipeline.predict_proba(matrix)[:, 1], event, background)
            found, _ = explainer.explain(event[None], background)
            np.testing.assert_allclose(found[0], expected, atol=1e-12)
            largest = max(largest, np.abs(found[0] - expected).max())
        print(f"Largest difference from the definition on the frozen forest: {largest:.1e}")


class Builder(unittest.TestCase):
    def test_a_failed_check_stops_the_build(self):
        with self.assertRaisesRegex(ValueError, "4 of 5"):
            Checks().add("x", "Validity", "Example", 4, 5, "test", unit="rows")

    def test_comparison_detects_changed_values(self):
        self.assertTrue(same({"a": [1, 0.5, None]}, {"a": [1, 0.5 + 1e-15, None]}))
        self.assertFalse(same({"a": 0.5}, {"a": 0.5001}))
        self.assertFalse(same({"a": 1}, {"a": 1, "b": 2}))

    def test_distribution_keeps_large_and_missing_values_apart(self):
        found = distribution(np.array([0.0, 1.0, 5.0, 900.0, np.nan]), [0.0, 1.0, 2.0, 10.0])
        self.assertEqual((found["count"], found["missing"], found["histogram"]), (5, 1, [1, 1, 2]))


@unittest.skipUnless(REPORT.is_file(), "The report has not been built")
class IndependentMetrics(unittest.TestCase):
    """Score the retained test split and derive every number without the report's code."""

    @classmethod
    def setUpClass(cls):
        study = ROOT / "phase4-study"
        rows = read_jsonl(study / "data/test/enriched.jsonl")
        truth = {row["event_id"]: row["label"] for row in read_jsonl(study / "data/test/ground_truth.jsonl")}
        cls.labels = np.array([truth[row["event_id"]] for row in rows])
        cls.operations = np.array([row["operation"] for row in rows])
        matrix = feature_matrix(rows)
        models = joblib.load(study / "frozen" / "comparison.joblib")
        cls.scores = {}
        for name in CANDIDATES:
            raw, risk = raw_scores(models[name], matrix), np.empty(len(rows))
            for code, reference in enumerate(models[name]["references"]):
                own = np.flatnonzero(matrix[:, OPERATION] == code)
                risk[own] = [100 * np.count_nonzero(reference < value) / len(reference) for value in raw[own]]
            cls.scores[name] = risk
        cls.report = json.loads(REPORT.read_text())["evaluation"]
        cls.recorded = json.loads((study / "results" / "metrics.json").read_text())["models"]

    def scopes(self):
        for name in CANDIDATES:
            for scope, view in self.report["models"][name]["scopes"].items():
                rows = np.ones(len(self.labels), bool) if scope == "ALL" else self.operations == scope
                yield name, scope, view, self.labels[rows], self.scores[name][rows]

    def test_confusion_counts_and_derived_metrics(self):
        for name, scope, view, labels, scores in self.scopes():
            for level, cutoff in (("elevated", 95), ("critical", 99)):
                with self.subTest(name=name, scope=scope, level=level):
                    flagged = scores >= cutoff
                    tp, fp = (flagged & (labels == 1)).sum(), (flagged & (labels == 0)).sum()
                    fn, tn = (labels == 1).sum() - tp, (labels == 0).sum() - fp
                    self.assertEqual(view[level]["confusion_matrix"], [[tn, fp], [fn, tp]])
                    self.assertAlmostEqual(view[level]["false_positive_rate"], fp / (fp + tn), places=12)
                    if tp + fn:
                        self.assertAlmostEqual(view[level]["precision"], tp / (tp + fp), places=12)
                        self.assertAlmostEqual(view[level]["recall"], tp / (tp + fn), places=12)
                        self.assertAlmostEqual(view[level]["f1"], 2 * tp / (2 * tp + fp + fn), places=12)
                    if scope == "ALL":
                        self.assertEqual(self.recorded[name][level]["confusion_matrix"], [[tn, fp], [fn, tp]])

    def test_areas_under_both_curves(self):
        for name, scope, view, labels, scores in self.scopes():
            if len(set(labels)) < 2:
                self.assertIsNone(view["roc_auc"])
                self.assertIsNone(view["curve"])
                continue
            with self.subTest(name=name, scope=scope):
                area = seen = found = 0
                for value in np.unique(scores)[::-1]:
                    here = scores == value
                    gained = labels[here].sum()
                    seen, found = seen + here.sum(), found + gained
                    area += gained / labels.sum() * found / seen
                self.assertAlmostEqual(view["elevated"]["pr_auc_average_precision"], area, places=12)
                normal = np.sort(scores[labels == 0])
                positive = scores[labels == 1]
                below = np.searchsorted(normal, positive, "left") + np.searchsorted(normal, positive, "right")
                self.assertAlmostEqual(view["roc_auc"], below.mean() / 2 / len(normal), places=12)

    def test_every_curve_and_sweep_point(self):
        for name, scope, view, labels, scores in self.scopes():
            points = view["sweep"] + (view["curve"]["points"] if view["curve"] else [])
            for threshold, *counts in points:
                flagged = scores >= threshold
                tp, fp = int(labels[flagged].sum()), int((1 - labels[flagged]).sum())
                expected = [int((labels == 0).sum()) - fp, fp, int(labels.sum()) - tp, tp]
                self.assertEqual(counts, expected, (name, scope, threshold))


if __name__ == "__main__":
    unittest.main()
