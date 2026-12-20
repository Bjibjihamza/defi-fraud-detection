from datetime import UTC, datetime, timedelta
from unittest import TestCase

from pydantic import ValidationError

from ingestion.schemas import OnchainEvent, Session
from processing.feature_engineering import calculate_features


class FeatureTests(TestCase):
    time = datetime(2026, 1, 1, tzinfo=UTC)

    def row(self, block, age, amount, recipient, operation="PAYMENT", index=1):
        return {
            "block_number": block,
            "tx_index": 0,
            "log_index": index,
            "block_timestamp": self.time - timedelta(seconds=age),
            "amount_raw": amount * 10**18,
            "recipient": recipient,
            "operation": operation,
        }

    def test_unordered_history_ties_boundaries_and_future_rows(self):
        current = self.row(8, 0, 30, "alice", index=2)
        history = [
            self.row(9, 0, 999, "future"),
            self.row(2, 3601, 10, "alice"),
            self.row(8, 0, 20, "bob"),
            current,
            self.row(7, 60, 15, None, "LOAN_ISSUED"),
            self.row(6, 3600, 40, "carol"),
            self.row(8, 0, 999, "future", index=3),
        ]
        features = calculate_features(current, history, 2, 18)
        self.assertEqual(features["amount"], 30)
        self.assertEqual(features["tx_count_1min"], 2)
        self.assertEqual(features["tx_count_1h"], 3)
        self.assertAlmostEqual(features["avg_amount"], 70 / 3)
        self.assertAlmostEqual(features["amount_ratio"], 90 / 70)
        self.assertEqual(features["unique_recipients"], 2)
        self.assertFalse(features["new_recipient"])
        self.assertEqual(features["time_since_last_tx"], 0)
        self.assertEqual(features["active_loans"], 2)
        self.assertEqual(features["operation_type"], 0)
        self.assertFalse(features["history_missing"])

    def test_new_wallet_and_exact_raw_numeric_conversion(self):
        current = self.row(1, 0, 1, None, "LOAN_REPAID")
        current["amount_raw"] = 2**256 - 1
        features = calculate_features(current, [], 1, 18)
        self.assertEqual(features["amount"], 1.157920892373162e59)
        self.assertIsNone(features["avg_amount"])
        self.assertIsNone(features["amount_ratio"])
        self.assertIsNone(features["time_since_last_tx"])
        self.assertTrue(features["history_missing"])
        self.assertEqual(features["operation_type"], 2)


class WireTests(TestCase):
    session = {
        "schema_version": 1,
        "chain_id": 31337,
        "tx_hash": "0x" + "a" * 64,
        "session_id": "session-1",
        "device_id": "device-01",
        "submitted_at": "2026-01-01T00:00:00Z",
    }

    def test_rejects_labels_noncanonical_hashes_and_missing_version(self):
        self.assertEqual(
            Session.model_validate(self.session).key, f"31337:{self.session['tx_hash']}"
        )
        for change in (
            {"scenario": "S2"},
            {"expected_label": 1},
            {"tx_hash": "0x12"},
            {"submitted_at": "2026-02-30T00:00:00Z"},
            {"chain_id": "31337"},
            {"schema_version": True},
            {"schema_version": 1.0},
        ):
            with self.subTest(change=change), self.assertRaises(ValidationError):
                Session.model_validate(self.session | change)
        with self.assertRaises(ValidationError):
            Session.model_validate(
                {
                    key: val
                    for key, val in self.session.items()
                    if key != "schema_version"
                }
            )

    def test_session_timestamp_normalizes_fractional_notation(self):
        base = Session.model_validate(self.session)
        self.assertEqual(
            base,
            Session.model_validate(
                self.session | {"submitted_at": "2026-01-01T00:00:00.000Z"}
            ),
        )
        precise = Session.model_validate(
            self.session | {"submitted_at": "2026-01-01T00:00:00.123456Z"}
        )
        self.assertEqual(precise.submitted_at, "2026-01-01T00:00:00.123456Z")

    def test_amount_bounds_and_consistent_loan_fields(self):
        event = {
            "schema_version": 1,
            "chain_id": 31337,
            "tx_hash": "0x" + "a" * 64,
            "block_number": 2,
            "block_hash": "0x" + "b" * 64,
            "log_index": 0,
            "tx_index": 0,
            "block_timestamp": "2026-01-01T00:00:00Z",
            "contract_address": "0x" + "c" * 40,
            "operation": "LOAN_REPAID",
            "actor": "0x" + "d" * 40,
            "recipient": None,
            "amount_raw": str(2**256 - 1),
            "loan_id": 1,
            "remaining_debt_raw": "0",
        }
        self.assertEqual(
            OnchainEvent.model_validate(event).event_id, f"31337:{event['tx_hash']}:0"
        )
        self.assertEqual(
            OnchainEvent.model_validate(event),
            OnchainEvent.model_validate(
                event | {"block_timestamp": "2026-01-01T00:00:00.000000Z"}
            ),
        )
        for change in (
            {"loan_id": None},
            {"remaining_debt_raw": None},
            {"amount_raw": str(2**256)},
            {"amount_raw": "01"},
            {"recipient": "0x" + "e" * 40},
        ):
            with self.subTest(change=change), self.assertRaises(ValidationError):
                OnchainEvent.model_validate(event | change)
