"""Worker sessions and pipeline states that the live history does not contain.

Run with tests/exercise_phase63_db.sh, which provides a disposable copy of the database.
Table changes happen in temporary tables and are rolled back.
"""

from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import patch

from psycopg import sql

from backend import infrastructure, store
from ingestion.runtime import schema
from tests.database_access import disposable_database

TABLES = (
    "transactions", "enriched_transactions", "predictions", "prediction_events", "alerts",
    "audit_proofs", "audit_attempts", "orphaned_transactions", "outbox", "lab_steps",
)  # fmt: skip


class InfrastructureDatabaseTest(TestCase):
    def setUp(self):
        self.db = disposable_database()
        self.addCleanup(self.db.close)
        self.db.autocommit = False
        self.addCleanup(self.db.rollback)
        for table in TABLES:
            self.db.execute(
                sql.SQL("CREATE TEMP TABLE {} ON COMMIT DROP AS TABLE {}.{}").format(
                    sql.Identifier(table), sql.Identifier(schema()), sql.Identifier(table)
                )
            )

        @contextmanager
        def shared():
            yield self.db

        replaced = patch.object(store, "snapshot", shared)
        replaced.start()
        self.addCleanup(replaced.stop)

    def stages(self):
        return {item["id"]: item for item in infrastructure.read_database()["stages"]}

    def test_worker_session_appears_and_disappears(self):
        self.assertFalse(infrastructure.read_database()["workers"]["collector"]["held"])
        worker = disposable_database()
        self.addCleanup(worker.close)
        worker.execute("SELECT pg_advisory_lock(hashtext(%s))", (f"{schema()}:collector",))
        found = infrastructure.read_database()["workers"]
        self.assertTrue(found["collector"]["held"])
        self.assertLess(found["collector"]["age"], 5)
        self.assertFalse(found["enricher"]["held"])
        # A lock on another name, or with two keys, is not a worker.
        worker.execute("SELECT pg_advisory_unlock_all()")
        worker.execute("SELECT pg_advisory_lock(0, hashtext(%s))", (f"{schema()}:collector",))
        self.assertFalse(infrastructure.read_database()["workers"]["collector"]["held"])

    def test_missing_records_become_waiting_work(self):
        before = self.stages()
        event = self.db.execute(
            "SELECT event_id,a.alert_id FROM pg_temp.predictions p JOIN pg_temp.alerts a USING (event_id,revision,model_version)"
            " WHERE a.severity='CRITICAL' AND event_id IN (SELECT event_id FROM pg_temp.transactions) ORDER BY 1 LIMIT 1"
        ).fetchone()
        self.assertIsNotNone(event)

        self.db.execute("UPDATE pg_temp.audit_proofs SET status='FAILED',confirmed_at=NULL,retryable=true WHERE alert_id=%s", (event["alert_id"],))
        failed = infrastructure.read_database()
        now = {item["id"]: item for item in failed["stages"]}
        self.assertEqual((now["anchoring"]["count"], now["anchoring"]["pending"]), (before["anchoring"]["count"] - 1, before["anchoring"]["pending"] + 1))
        self.assertEqual(now["evidence"]["count"], before["evidence"]["count"])
        self.assertEqual((failed["facts"]["proofs"]["FAILED"], failed["facts"]["retryable_proofs"]), (1, 1))

        self.db.execute("DELETE FROM pg_temp.audit_proofs WHERE alert_id=%s", (event["alert_id"],))
        now = self.stages()
        self.assertEqual((now["evidence"]["count"], now["evidence"]["pending"]), (before["evidence"]["count"] - 1, before["evidence"]["pending"] + 1))

        self.db.execute("DELETE FROM pg_temp.alerts WHERE alert_id=%s", (event["alert_id"],))
        self.db.execute("DELETE FROM pg_temp.predictions WHERE event_id=%s", (event["event_id"],))
        self.db.execute("DELETE FROM pg_temp.prediction_events WHERE event_id=%s", (event["event_id"],))
        now = self.stages()
        self.assertEqual((now["inference"]["count"], now["inference"]["pending"]), (before["inference"]["count"] - 1, before["inference"]["pending"] + 1))
        self.assertEqual(now["alert"]["count"], before["alert"]["count"] - 1)

        self.db.execute("DELETE FROM pg_temp.enriched_transactions WHERE event_id=%s", (event["event_id"],))
        now = self.stages()
        self.assertEqual((now["features"]["count"], now["features"]["pending"]), (before["features"]["count"] - 1, before["features"]["pending"] + 1))
        self.assertEqual(now["inference"]["pending"], before["inference"]["pending"])
        self.assertEqual(now["ingestion"], before["ingestion"])

    def test_unsent_messages_are_waiting(self):
        self.db.execute("UPDATE pg_temp.outbox SET sent_at=NULL WHERE message_id IN (SELECT message_id FROM pg_temp.outbox WHERE topic='transactions.onchain' ORDER BY message_id LIMIT 3)")
        found = infrastructure.read_database()
        row = next(item for item in found["facts"]["outbox"] if item["topic"] == "transactions.onchain")
        self.assertEqual(row["pending"], 3)
        self.assertIsNotNone(row["oldest_pending_at"])
        self.assertEqual({item["id"]: item for item in found["stages"]}["collection"]["pending"], 3)

    def test_empty_history_has_no_invented_values(self):
        for table in TABLES:
            self.db.execute(sql.SQL("DELETE FROM pg_temp.{}").format(sql.Identifier(table)))
        for item in self.stages().values():
            self.assertEqual((item["count"], item["last_at"], item["last_event_id"]), (0, None, None), item)
        result = infrastructure.performance()
        for timing in result["timings"]:
            self.assertEqual((timing["count"], timing["median_ms"], timing["p95_ms"], timing["first_at"]), (0, None, None, None), timing["id"])
        self.assertEqual((result["gas_used"]["count"], result["gas_used"]["median"]), (0, None))

    def test_p95_needs_enough_samples(self):
        self.db.execute("DELETE FROM pg_temp.lab_steps WHERE ctid NOT IN (SELECT ctid FROM pg_temp.lab_steps WHERE state='MINED' ORDER BY submitted_at LIMIT 19)")
        timing = infrastructure.performance()["timings"][0]
        self.assertEqual((timing["id"], timing["count"], timing["p95_ms"]), ("submit_receipt", 19, None))
        self.assertIsNotNone(timing["median_ms"])
