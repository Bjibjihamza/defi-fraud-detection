"""Check the ML API without a database: report trust, live measurements and explanations."""

import hashlib
import json
import os
import tempfile
import unittest
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from backend import ml_quality as ml
from processing.feature_engineering import calculate_features

EVENT = "31337:0x" + "a" * 64 + ":1"
SOURCE = Path("data/ml/phase6.6")
FROZEN = Path("data/ml/phase4-study/frozen/metadata.json")


def signed(report):
    """A changed report with a correct checksum of its own, as a careless rebuild would have."""
    body = {key: value for key, value in report.items() if key != "report_sha256"}
    return body | {
        "report_sha256": hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    }


@unittest.skipUnless((SOURCE / "report.json").is_file(), "The report has not been built")
class ReportFiles(unittest.TestCase):
    """Uses copies of the built report. The originals are never written."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.metadata = self.root / "metadata.json"
        self.metadata.write_bytes(FROZEN.read_bytes())
        for name, value in (("REPORT", self.root), ("METADATA", self.metadata)):
            change = patch.object(ml, name, value)
            change.start()
            self.addCleanup(change.stop)
        self.content = (SOURCE / "report.json").read_bytes()
        self.report = json.loads(self.content)

    def write(self, content, name="report.json"):
        if not isinstance(content, bytes):
            content = json.dumps(content).encode()
        (self.root / name).write_bytes(content)

    def refused(self, text, call=ml.load_report):
        with self.assertRaises(HTTPException) as raised:
            call()
        self.assertEqual(raised.exception.status_code, 503)
        self.assertIn(text, raised.exception.detail)

    def test_missing_report_affects_only_report_routes(self):
        for call in (ml.model, ml.evaluation, ml.datasets, ml.explainability, ml.coverage, ml.shift,
                     lambda: ml.feature("amount"), lambda: ml.explanation(EVENT)):
            self.refused("not been built", call)
        with patch.object(ml, "live_rows", lambda: ([], 18)):
            self.assertEqual(ml.quality()["events"], 0)

    def test_any_invalid_content_is_refused(self):
        for content in (b"", b"{", b"null", b"[]", b"7", b"{}", b"\xff\xfe", self.content[:-200], b"[" * 100_000):
            with self.subTest(content=content[:9]):
                self.write(content)
                self.refused("damaged")
        self.write(self.content)
        self.assertEqual(ml.load_report()["model"]["kind"], "random_forest")

    def test_replacement_is_noticed_with_unchanged_size_and_time(self):
        self.write(self.content)
        ml.load_report()
        path = self.root / "report.json"
        before = path.stat()
        changed = self.content.replace(b'"seed":731', b'"seed":732', 1)
        self.assertNotEqual(changed, self.content)
        self.write(changed)
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        after = path.stat()
        self.assertEqual((after.st_size, after.st_mtime_ns, after.st_ino), (before.st_size, before.st_mtime_ns, before.st_ino))
        self.refused("damaged")
        path.unlink()
        self.refused("not been built")

    def test_a_correctly_signed_but_wrong_report_is_refused(self):
        def matrix(report):
            report["evaluation"]["models"]["random_forest"]["scopes"]["ALL"]["elevated"]["confusion_matrix"][1] = [59, 1501]

        def recall(report):
            report["evaluation"]["models"]["random_forest"]["scopes"]["ALL"]["elevated"]["recall"] = 0.9

        def threshold(report):
            report["model"]["thresholds"]["critical"] = 90.0

        def calibration(report):
            report["model"]["calibration"]["LOAN_REPAID"]["critical"] = 0.8

        def dataset(report):
            report["datasets"][3]["sha256"] = "0" * 64

        def test_split(report):
            report["evaluation"]["test_sha256"] = "0" * 64

        def missing_part(report):
            del report["features"]["amount"]

        def wrong_type(report):
            report["importance"]["features"][0]["impurity"] = "high"

        def version(report):
            report["schema_version"] = 2

        for change in (matrix, recall, threshold, calibration, dataset, test_split, missing_part, wrong_type, version):
            with self.subTest(change=change.__name__):
                report = json.loads(self.content)
                change(report)
                self.write(signed(report))
                self.refused("damaged")
        self.write(signed(self.report))
        self.assertEqual(ml.load_report()["report_sha256"], self.report["report_sha256"])

    def test_a_different_or_missing_model_invalidates_a_cached_report(self):
        self.write(self.content)
        ml.load_report()
        self.metadata.write_bytes(FROZEN.read_bytes() + b"\n")
        self.refused("another model")
        self.metadata.unlink()
        self.refused("metadata cannot be read")

    def test_explanations_need_the_exact_file_and_prediction(self):
        self.write(self.content)
        content = (SOURCE / "explanations.json").read_bytes()
        self.write(content, "explanations.json")
        stored = json.loads(content)
        key, item = next(iter(stored["items"].items()))
        event, revision = key.split("@")
        row = {"event_id": event, "revision": int(revision), "model_version": stored["model_version"],
               "features": item["features"], "risk_score": item["risk_score"], "scored_at": datetime(2026, 12, 23, tzinfo=UTC)}
        records = []

        class Database:
            def execute(self, *_):
                return self

            def fetchone(self):
                return records[0] if records else None

            def fetchall(self):
                return records

        @contextmanager
        def snapshot():
            yield Database()

        with patch.object(ml.store, "snapshot", snapshot):
            with self.assertRaises(HTTPException) as raised:
                ml.explanation(event)
            self.assertEqual(raised.exception.status_code, 404)
            records[:] = [row]
            found = ml.explanation(event)
            self.assertEqual(found["state"], "AVAILABLE")
            total = found["background"]["mean_output"] + sum(c["contribution"] for c in found["contributions"])
            self.assertAlmostEqual(total, found["raw_output"], places=12)
            for change in ({"revision": 9}, {"model_version": "m2"}, {"risk_score": -1.0}, {"features": item["features"] | {"amount": 0.5}}):
                with self.subTest(change=change):
                    records[:] = [row | change]
                    other = ml.explanation(event)
                    self.assertEqual(other["state"], "NOT_COMPUTED")
                    self.assertNotIn("contributions", other)
            newer = row | {"event_id": EVENT, "scored_at": datetime(2026, 12, 24, tzinfo=UTC)}
            records[:] = [row, newer]
            covered = ml.coverage()
            self.assertEqual((covered["predictions"], covered["explained"], covered["not_explained"]), (2, 1, 1))
            self.assertEqual(covered["first_not_explained_at"], newer["scored_at"])
            self.write(content.replace(b"0", b"1", 1), "explanations.json")
            self.refused("explanations are damaged", lambda: ml.explanation(event))
            self.refused("explanations are damaged", ml.coverage)
            (self.root / "explanations.json").unlink()
            self.refused("explanations cannot be read", ml.coverage)


class Measurements(unittest.TestCase):
    def test_distribution_and_distance(self):
        edges = [0.0, 1.0, 2.0, 10.0]
        found = ml.distribution([0, 1, 5, 900, None], edges)
        self.assertEqual((found["count"], found["missing"], found["histogram"]), (5, 1, [1, 1, 2]))
        self.assertEqual(found["quantiles"][2], 3)
        empty = ml.distribution([None], edges)
        self.assertIsNone(empty["quantiles"])
        self.assertIsNone(ml.distance(found, empty))
        self.assertEqual(ml.distance(found, found), 0)
        self.assertEqual(ml.distance(ml.distribution([0, 0], edges), ml.distribution([5], edges)), 1)
        yes, no = ml.distribution([True, True], None), ml.distribution([False, True], None)
        self.assertEqual((yes["true"], ml.distance(yes, no)), (2, 0.5))

    def rows(self):
        start, unit = datetime(2026, 12, 20, tzinfo=UTC), 10**18
        plan = [("PAYMENT", None, 5, None), ("LOAN_ISSUED", 1, 100, None), ("LOAN_REPAID", 1, 40, 60), ("LOAN_REPAID", 1, 60, 0), ("PAYMENT", None, 7, None)]
        rows, active = [], [0, 0, 1, 1, 0]
        for index, (operation, loan, amount, debt) in enumerate(plan):
            row = {
                "block_number": index, "tx_index": 0, "log_index": 0, "block_timestamp": start + timedelta(seconds=30 * index),
                "actor": "0xa", "recipient": "0xb" if operation == "PAYMENT" else None, "operation": operation,
                "amount_raw": amount * unit, "loan_id": loan, "remaining_debt_raw": None if debt is None else debt * unit,
            }
            row["features"] = calculate_features(row, rows, active[index], 18)
            rows.append(row)
        return rows

    def test_replay_accepts_correct_records_and_finds_changes(self):
        self.assertEqual(ml.replay(self.rows(), 18), ((5, 5), (2, 2)))
        changed = self.rows()
        changed[3]["features"] = changed[3]["features"] | {"active_loans": 0}
        self.assertEqual(ml.replay(changed, 18)[0], (4, 5))
        changed = self.rows()
        changed[2]["remaining_debt_raw"] += 1
        self.assertEqual(ml.replay(changed, 18)[1], (0, 2))

    def test_timing_without_records_is_unavailable(self):
        self.assertIsNone(ml.timing("x", "X", [])["p50_ms"])
        self.assertEqual(ml.timing("x", "X", [timedelta(seconds=1), timedelta(seconds=3)])["p50_ms"], 2000)

    def test_only_reads_are_offered(self):
        self.assertEqual({method for route in ml.router.routes for method in route.methods}, {"GET"})


if __name__ == "__main__":
    unittest.main()
