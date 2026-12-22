"""Network endpoint states that the live chain does not currently contain.

Run with tests/exercise_phase63_db.sh, which provides a disposable copy of the database.
Writes also name pg_temp explicitly and are rolled back, so they cannot reach real tables.
"""

from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import patch

from psycopg import sql

from backend import network, store
from ingestion.runtime import schema
from tests.database_access import disposable_database

DEFAULTS = dict.fromkeys(
    (
        "window_seconds start end operation severity wallet "
        "min_amount max_amount tx_hash run_id"
    ).split()
)


class NetworkTest(TestCase):
    def setUp(self):
        self.db = disposable_database()
        self.addCleanup(self.db.close)
        # The connection autocommits, and ON COMMIT DROP needs an open transaction.
        self.db.autocommit = False
        self.addCleanup(self.db.rollback)
        for table in ("transactions", "predictions", "alerts", "audit_proofs"):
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
        self.event = next(e for e in self.read().events if e.proof_status)

    def read(self, limit=1000, **filters):
        return network.NetworkSnapshot.model_validate(
            network.network(limit=limit, **DEFAULTS | filters)
        )

    def current(self):
        return next(
            (e for e in self.read().events if e.event_id == self.event.event_id), None
        )

    def test_missing_prediction_is_pending_not_normal(self):
        self.db.execute(
            "DELETE FROM pg_temp.predictions WHERE event_id=%s", (self.event.event_id,)
        )
        event = self.current()
        self.assertEqual(event.prediction_status, "PENDING")
        self.assertIsNone(event.severity)
        self.assertIsNone(event.risk_score)
        pending = self.read(severity=["PENDING"]).events
        self.assertEqual([e.event_id for e in pending], [self.event.event_id])
        normal = self.read(severity=["NORMAL"]).events
        self.assertNotIn(self.event.event_id, {e.event_id for e in normal})

    def test_replacement_never_inherits_the_former_score_or_proof(self):
        self.db.execute(
            """
            UPDATE pg_temp.transactions SET revision=revision+1,block_hash=%s
            WHERE event_id=%s
            """,
            ("0x" + "11" * 32, self.event.event_id),
        )
        event = self.current()
        self.assertEqual(event.revision, self.event.revision + 1)
        self.assertEqual(event.prediction_status, "PENDING")
        self.assertIsNone(event.alert_id)
        self.assertIsNone(event.proof_status)

    def test_retracted_event_leaves_the_graph_and_totals(self):
        before = self.read()
        self.db.execute(
            "DELETE FROM pg_temp.transactions WHERE event_id=%s", (self.event.event_id,)
        )
        after = self.read()
        self.assertIsNone(self.current())
        self.assertEqual(after.matched_events, before.matched_events - 1)

        def total(snapshot):
            return sum(
                int(e.lifetime.incoming_raw) for e in snapshot.entities if e.lifetime
            )

        self.assertEqual(total(before) - total(after), int(self.event.amount_raw))

    def test_limit_is_reported_and_keeps_the_newest_events(self):
        full, part = self.read(), self.read(limit=5)
        self.assertTrue(part.truncated)
        self.assertEqual(part.matched_events, full.matched_events)
        self.assertEqual(part.events, full.events[:5])

    def test_amounts_and_windows_are_exact(self):
        amount = "0.000000000000000001"
        self.db.execute(
            "UPDATE pg_temp.transactions SET amount_raw=1 WHERE event_id=%s",
            (self.event.event_id,),
        )
        found = self.read(max_amount=amount).events
        self.assertEqual([e.event_id for e in found], [self.event.event_id])
        window = self.read(window_seconds=900)
        self.assertEqual(
            (window.latest_event_at - window.window_start).total_seconds(), 900
        )
        self.assertTrue(
            all(e.block_timestamp >= window.window_start for e in window.events)
        )

    def test_unreadable_manifest_leaves_wallets_unlabelled(self):
        with patch.object(network, "deployment_path", side_effect=OSError):
            snapshot = self.read()
        self.assertFalse(snapshot.labels_available)
        self.assertTrue(
            all(e.label is None for e in snapshot.entities if e.type == "wallet")
        )
