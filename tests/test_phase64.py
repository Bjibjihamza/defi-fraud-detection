"""Investigation states that the live history does not contain.

Run with tests/exercise_phase63_db.sh, which provides a disposable copy of the database.
Writes also name pg_temp explicitly and are rolled back, so they cannot reach real tables.
"""

from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import patch

from fastapi import HTTPException
from psycopg import sql

from backend import investigation, store
from ingestion.runtime import schema
from tests.database_access import disposable_database

LIST_DEFAULTS = {
    "limit": 100,
    "offset": 0,
    "sort": "time",
    "direction": "desc",
    "alerts_only": False,
    "scope": "canonical",
} | dict.fromkeys(
    (
        "start end operation severity audit_status wallet min_amount max_amount "
        "min_score max_score tx_hash alert_id run_id"
    ).split()
)
TABLES = (
    "transactions",
    "predictions",
    "prediction_events",
    "alerts",
    "audit_proofs",
    "enriched_transactions",
    "orphaned_transactions",
    "sessions",
    "outbox",
)
NEW_HASH = "0x" + "11" * 32


class InvestigationTest(TestCase):
    def setUp(self):
        self.db = disposable_database()
        self.addCleanup(self.db.close)
        # The connection autocommits, and ON COMMIT DROP needs an open transaction.
        self.db.autocommit = False
        self.addCleanup(self.db.rollback)
        for table in TABLES:
            self.db.execute(
                sql.SQL("CREATE TEMP TABLE {} ON COMMIT DROP AS TABLE {}.{}").format(
                    sql.Identifier(table),
                    sql.Identifier(schema()),
                    sql.Identifier(table),
                )
            )

        @contextmanager
        def shared():
            yield self.db

        patcher = patch.object(store, "snapshot", shared)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.event = self.list(audit_status=["CONFIRMED"]).items[0]
        self.id = self.event.event_id

    def list(self, **filters):
        return investigation.Records.model_validate(
            investigation.events(**LIST_DEFAULTS | filters)
        )

    def detail(self, revision=None, event_id=None):
        return investigation.Investigation.model_validate(
            investigation.event_detail(event_id or self.id, revision)
        )

    def execute(self, statement, *params):
        self.assertEqual(self.db.execute(statement, params).rowcount, 1)

    def reorganize(self, replacement):
        """The rows a reorganization leaves behind, with or without a new inclusion."""
        old = self.db.execute(
            "SELECT * FROM transactions WHERE event_id=%s", (self.id,)
        ).fetchone()
        self.execute(
            "INSERT INTO pg_temp.orphaned_transactions VALUES (%s,%s,%s,clock_timestamp())",
            self.id,
            old["revision"],
            old["block_hash"],
        )
        self.execute(
            "UPDATE pg_temp.predictions SET retracted_at=clock_timestamp() WHERE event_id=%s",
            self.id,
        )
        self.execute(
            "UPDATE pg_temp.alerts SET retracted_at=clock_timestamp() WHERE event_id=%s",
            self.id,
        )
        self.execute(
            "DELETE FROM pg_temp.enriched_transactions WHERE event_id=%s", self.id
        )
        if replacement:
            self.execute(
                """
                UPDATE pg_temp.transactions SET revision=revision+1,block_hash=%s
                WHERE event_id=%s
                """,
                NEW_HASH,
                self.id,
            )
        else:
            self.execute("DELETE FROM pg_temp.transactions WHERE event_id=%s", self.id)
        return old

    def test_missing_prediction_is_pending_not_normal(self):
        self.execute("DELETE FROM pg_temp.predictions WHERE event_id=%s", self.id)
        pending = self.list(severity=["PENDING"])
        self.assertEqual([item.event_id for item in pending.items], [self.id])
        self.assertIsNone(pending.items[0].severity)
        self.assertEqual(self.list(severity=["NORMAL"], tx_hash=self.event.tx_hash).total, 0)
        # Unscored events sort last in both directions and never match a score range.
        for direction in ("asc", "desc"):
            total = self.list().total
            last = self.list(
                sort="score", direction=direction, limit=1, offset=total - 1
            )
            self.assertEqual(last.items[0].event_id, self.id)
        self.assertEqual(self.list(min_score=0, tx_hash=self.event.tx_hash).total, 0)
        detail = self.detail()
        self.assertIsNone(detail.prediction)
        self.assertIsNone(detail.calibration)
        self.assertIsNone(detail.alert_id)
        self.assertEqual(len(detail.features), 11)
        for stage in ("prediction", "alert", "proof"):
            self.assertEqual(detail.stages[stage].state, "PENDING")
            self.assertIsNone(detail.stages[stage].at)

    def test_unenriched_event_has_no_features_and_unknown_context(self):
        for table in ("predictions", "enriched_transactions"):
            self.execute(f"DELETE FROM pg_temp.{table} WHERE event_id=%s", self.id)
        self.db.execute(
            "DELETE FROM pg_temp.outbox WHERE message_id LIKE %s",
            (f"enriched:{self.id}:%",),
        )
        detail = self.detail()
        self.assertIsNone(detail.features)
        self.assertIsNone(detail.context.missing)
        self.assertEqual(detail.stages["features"].state, "PENDING")

    def test_missing_context_is_reported_beside_a_valid_score(self):
        self.execute("DELETE FROM pg_temp.sessions WHERE tx_hash=%s", self.event.tx_hash)
        self.execute(
            "UPDATE pg_temp.enriched_transactions SET context_missing=true WHERE event_id=%s",
            self.id,
        )
        detail = self.detail()
        self.assertTrue(detail.context.missing)
        self.assertIsNone(detail.context.session_id)
        self.assertEqual(detail.stages["correlated"].state, "INCOMPLETE")
        self.assertEqual(detail.prediction.risk_score, self.event.risk_score)

    def test_replaced_event_keeps_two_separate_revisions(self):
        before = self.detail()
        old = self.reorganize(replacement=True)
        current = self.detail()
        self.assertEqual(current.transaction.revision, old["revision"] + 1)
        self.assertEqual(current.transaction.block_hash, NEW_HASH)
        self.assertIsNone(current.prediction)
        self.assertIsNone(current.proof)
        self.assertIsNone(current.stages["collected"].at)

        former = self.detail(old["revision"])
        self.assertFalse(former.transaction.canonical)
        self.assertEqual(former.transaction.block_hash, old["block_hash"])
        self.assertEqual(former.transaction.amount_raw, before.transaction.amount_raw)
        self.assertEqual(former.prediction.risk_score, before.prediction.risk_score)
        self.assertEqual(former.features, before.features)
        self.assertEqual(former.alert_id, before.alert_id)
        self.assertIsNotNone(former.prediction.retracted_at)
        self.assertIsNone(former.history)
        self.assertEqual(
            [(r.revision, r.canonical, r.viewable) for r in current.revisions],
            [(old["revision"] + 1, True, True), (old["revision"], False, True)],
        )
        # The outbox still holds when the replaced event was collected and enriched.
        for stage in ("collected", "features"):
            self.assertIsNotNone(former.stages[stage].at, stage)
        # Its arrival time was replaced, so correlation is known but not when.
        self.assertEqual(former.stages["correlated"].state, "COMPLETE")
        self.assertIsNone(former.stages["correlated"].at)

        def revisions(scope):
            found = self.list(scope=scope, tx_hash=self.event.tx_hash)
            return {(item.revision, item.canonical) for item in found.items}

        self.assertEqual(revisions("canonical"), {(old["revision"] + 1, True)})
        self.assertEqual(revisions("historical"), {(old["revision"], False)})
        self.assertEqual(len(revisions("all")), 2)

    def test_removed_event_stays_available_as_history(self):
        self.reorganize(replacement=False)
        self.assertEqual(self.list(tx_hash=self.event.tx_hash).total, 0)
        detail = self.detail()
        self.assertFalse(detail.transaction.canonical)
        self.assertEqual(detail.proof.status, "CONFIRMED")
        found = self.list(scope="all", alert_id=self.event.alert_id).items
        self.assertEqual([item.event_id for item in found], [self.id])
        self.assertIsNotNone(found[0].retracted_at)

    def test_failed_and_orphaned_proofs_are_not_confirmed(self):
        for change, status, stage in (
            ("status='FAILED',retryable=false,confirmed_at=NULL", "FAILED", "FAILED"),
            ("status='PENDING',retryable=true,confirmed_at=NULL", "PENDING", "PENDING"),
            (
                "status='CONFIRMED',confirmed_at=now(),anchor_orphaned_at=now()",
                "ANCHOR_ORPHANED",
                None,
            ),
        ):
            with self.subTest(status):
                self.execute(
                    f"UPDATE pg_temp.audit_proofs SET {change} WHERE alert_id=%s",
                    self.event.alert_id,
                )
                found = self.list(audit_status=[status]).items
                self.assertEqual([item.event_id for item in found], [self.id])
                state = self.detail().stages["proof"].state
                self.assertNotEqual(state, "COMPLETE")
                if stage:
                    self.assertEqual(state, stage)

    def test_history_never_uses_later_events(self):
        """Changing everything after an event must not change its history."""
        rows = self.list(sort="time", direction="asc").items
        middle = rows[len(rows) // 2]
        before = self.detail(event_id=middle.event_id).history
        self.db.execute(
            """
            UPDATE pg_temp.transactions SET amount_raw=amount_raw*1000,remaining_debt_raw=0
            WHERE (block_number,tx_index,log_index) >
                  (SELECT block_number,tx_index,log_index FROM transactions WHERE event_id=%s)
            """,
            (middle.event_id,),
        )
        self.assertEqual(self.detail(event_id=middle.event_id).history, before)
        first = self.detail(event_id=rows[0].event_id).history
        self.assertEqual((first.total, first.recent, first.loans), (0, [], []))

    def test_amounts_are_exact_beyond_float_precision(self):
        raw = 10**24 + 1
        self.execute(
            "UPDATE pg_temp.transactions SET amount_raw=%s WHERE event_id=%s", raw, self.id
        )
        amount = "1000000.000000000000000001"
        found = self.list(min_amount=amount, max_amount=amount).items
        self.assertEqual([item.amount_raw for item in found], [str(raw)])
        self.assertEqual(self.detail().transaction.amount_raw, str(raw))

    def test_calibration_requires_the_exact_model(self):
        metadata = {
            "model_version": "another-model",
            "selected_model": "m",
            "raw_cutoffs_exclusive": {"m": {}},
        }
        with patch.object(investigation, "model_metadata", return_value=metadata):
            self.assertIsNone(self.detail().calibration)
        with patch.object(investigation, "model_metadata", side_effect=OSError):
            self.assertIsNone(self.detail().calibration)

    def test_unknown_event_and_revision_are_not_found(self):
        for event_id, revision in ((self.id, 999), ("31337:0x" + "0" * 64 + ":1", None)):
            with self.assertRaises(HTTPException) as refused:
                investigation.event_detail(event_id, revision)
            self.assertEqual(refused.exception.status_code, 404)

    def test_missing_receipt_is_not_reported_as_success(self):
        class Chain:
            class eth:
                block_number = 5

        with (
            patch.object(investigation, "lab_chain", return_value=(Chain, {}, {"AuditRegistry": 0})),
            patch.object(investigation, "receipt_for", return_value=None),
            patch.object(investigation, "proof_entry", return_value=None),
        ):
            result = investigation.Execution.model_validate(
                investigation.execution(self.id)
            )
        self.assertIsNone(result.receipt)
        self.assertIsNone(result.registry)
        with (
            patch.object(investigation, "lab_chain", side_effect=OSError),
            self.assertRaises(HTTPException) as refused,
        ):
            investigation.execution(self.id)
        self.assertEqual(refused.exception.status_code, 503)
