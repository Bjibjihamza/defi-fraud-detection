from collections import defaultdict
from datetime import datetime
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import numpy as np
from pydantic import ValidationError

from ingestion.schemas import OnchainEvent, Session
from machine_learning.generate_dataset import CHAIN_ID, DECIMALS, SOURCE, generate
from machine_learning.model import FEATURE_ORDER, calibrate, feature_matrix, risk_scores
from machine_learning.predict import load_artifact, predict, predict_records
from machine_learning.study_models import normal_reference, rank_scores
from machine_learning.train import read_jsonl, records_and_labels, train
from processing.feature_engineering import calculate_features


class DatasetTests(TestCase):
    def test_reproducible_disjoint_schema_compatible_and_chronological(self):
        with TemporaryDirectory() as temporary:
            roots = [Path(temporary) / name for name in ("a", "b")]
            sizes = {"train": 120, "validation": 80, "test": 90}
            manifest = generate(roots[0], 202604, sizes)
            generate(roots[1], 202604, sizes)
            self.assertEqual(manifest["source"], SOURCE)
            for file in roots[0].rglob("*.json*"):
                self.assertEqual(
                    file.read_bytes(),
                    (roots[1] / file.relative_to(roots[0])).read_bytes(),
                )
            unique = defaultdict(set)
            for split, size in sizes.items():
                directory = roots[0] / split
                records, labels = records_and_labels(directory)
                self.assertEqual(len(records), size)
                if split == "train":
                    self.assertEqual({item["label"] for item in labels}, {0})
                inputs = {record["event_id"]: record for record in records}
                sessions = list(
                    map(
                        Session.model_validate, read_jsonl(directory / "sessions.jsonl")
                    )
                )
                events = list(
                    map(
                        OnchainEvent.model_validate,
                        read_jsonl(directory / "events.jsonl"),
                    )
                )
                cross_split = {
                    "events": {event.event_id for event in events},
                    "actors": {event.actor for event in events},
                    "contracts": {event.contract_address for event in events},
                    "sessions": {session.session_id for session in sessions},
                    "seeds": {
                        campaign["seed"]
                        for campaign in manifest["splits"][split]["campaigns"]
                    },
                }
                for name, values in cross_split.items():
                    self.assertTrue(unique[name].isdisjoint(values))
                    unique[name].update(values)
                session_hashes = {session.tx_hash for session in sessions}
                self.assertEqual({event.chain_id for event in events}, {CHAIN_ID})
                self.assertTrue(
                    all(session.chain_id == CHAIN_ID for session in sessions)
                )
                past = defaultdict(list)
                active = defaultdict(dict)
                last_block = defaultdict(int)
                for event in events:
                    scope = (event.contract_address, event.actor)
                    self.assertGreater(
                        event.block_number, last_block[event.contract_address]
                    )
                    last_block[event.contract_address] = event.block_number
                    row = event.model_dump() | {
                        "block_timestamp": datetime.fromisoformat(event.block_timestamp)
                    }
                    if event.event_id in inputs:
                        enriched = inputs.pop(event.event_id)
                        self.assertFalse(
                            {"label", "expected_label", "scenario", "seed"}
                            & enriched.keys()
                        )
                        self.assertEqual(
                            enriched["context_missing"],
                            event.tx_hash not in session_hashes,
                        )
                        self.assertEqual(
                            enriched["features"],
                            calculate_features(
                                row, past[scope], len(active[scope]), DECIMALS
                            ),
                        )
                    past[scope].append(row)
                    if event.operation == "LOAN_ISSUED":
                        active[scope][event.loan_id] = int(event.amount_raw)
                    if event.operation == "LOAN_REPAID":
                        debt = int(event.remaining_debt_raw)
                        self.assertEqual(
                            active[scope][event.loan_id] - int(event.amount_raw), debt
                        )
                        if debt:
                            active[scope][event.loan_id] = debt
                        else:
                            del active[scope][event.loan_id]
                self.assertFalse(inputs)


class ModelTests(TestCase):
    def test_study_calibration_is_operation_conditional_and_conservative_on_ties(self):
        scores = np.tile(np.repeat(np.arange(10), 10), 3)
        operations = np.repeat(np.arange(3), 100)
        scores[operations == 1] += 50
        labels = np.zeros(300, dtype=int)
        reference = normal_reference(scores, operations, labels)
        ranks = rank_scores(scores, operations, reference)
        self.assertEqual(ranks.max(), 90.0)
        self.assertFalse(np.any(ranks >= 95))
        np.testing.assert_array_equal(
            rank_scores(np.array([8, 58, 10]), np.array([0, 1, 2]), reference),
            [80.0, 80.0, 100.0],
        )

    def test_calibration_monotonic_and_critical_budget(self):
        labels = np.asarray([0] * 95 + [1] * 10 + [0] * 5 + [1] * 10)
        raw = np.linspace(-0.2, 0.2, len(labels))
        settings = calibrate(raw, labels)
        scores = risk_scores(raw, settings["scale"])
        self.assertTrue(np.all(np.diff(scores) >= 0))
        self.assertEqual(tuple(scores[[0, -1]]), (0.0, 100.0))
        self.assertGreater(settings["critical"], settings["elevated"])
        self.assertLessEqual(settings["validation_critical_fpr"], 0.02)

    def test_artifact_without_test_split_and_metadata_independent_inference(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            dataset = root / "dataset"
            generate(dataset, 202604, {"train": 552, "validation": 240, "test": 250})
            (dataset / "test").rename(root / "held-out")
            metadata = train(dataset, root / "artifact", 731)
            self.assertEqual(len(metadata["dependencies"]), 20)
            records = read_jsonl(dataset / "train" / "enriched.jsonl")[:6]
            source = root / "artifact" / "model.joblib"
            artifact = load_artifact(source)
            selected = records[0]
            altered = selected | {
                "event_id": "changed",
                "actor": "other",
                "session": None,
                "context_missing": True,
                "block_timestamp": "2099-01-01T00:00:00Z",
                "scenario": "S2",
                "expected_label": 1,
            }
            self.assertEqual(FEATURE_ORDER, tuple(metadata["feature_order"]))
            np.testing.assert_equal(
                feature_matrix([selected]), feature_matrix([altered])
            )
            self.assertEqual(predict(artifact, selected), predict(artifact, altered))
            self.assertEqual(
                predict_records(artifact, records),
                predict_records(load_artifact(source), records),
            )
            self.assertEqual(
                predict(artifact, selected), predict_records(artifact, records)[0]
            )
            with self.assertRaises(ValidationError):
                predict(
                    artifact,
                    selected | {"features": selected["features"] | {"label": 1}},
                )
            with self.assertRaises(ValueError):
                predict(artifact, selected | {"kind": "retract"})
            with self.assertRaises(ValueError):
                predict(artifact, selected | {"operation": "UNKNOWN"})

    def test_optional_live_snapshot(self):
        source = os.environ.get("PHASE4_LIVE_RECORDS")
        artifact_path = os.environ.get("PHASE4_ARTIFACT")
        if not source or not artifact_path:
            self.skipTest(
                "set PHASE4_LIVE_RECORDS and PHASE4_ARTIFACT for the live snapshot"
            )
        records = read_jsonl(Path(source))
        self.assertEqual(len(records), 43)
        self.assertEqual(len({record["event_id"] for record in records}), 43)
        self.assertTrue(all(record["chain_id"] == 31337 for record in records))
        self.assertEqual(
            {record["operation"] for record in records},
            {"PAYMENT", "LOAN_ISSUED", "LOAN_REPAID"},
        )
        artifact = load_artifact(Path(artifact_path))
        first = predict_records(artifact, records)
        self.assertEqual(
            first, predict_records(load_artifact(Path(artifact_path)), records)
        )
        self.assertEqual(first, [predict(artifact, record) for record in records])
        for item in first:
            self.assertEqual(set(item), {"risk_score", "severity", "model_version"})
            self.assertLessEqual(0, item["risk_score"])
            self.assertLessEqual(item["risk_score"], 100)
            self.assertIn(item["severity"], {"NORMAL", "ELEVATED", "CRITICAL"})
