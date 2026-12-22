"""PostgreSQL integration checks using session-local tables for simulated retractions."""

from unittest import TestCase
from uuid import uuid4

from psycopg import sql

from backend import simulations, store
from ingestion.runtime import schema
from tests.database_access import disposable_database


class MonitoringStoreTest(TestCase):
    def test_replacement_exposes_canonical_and_historical_versions(self):
        with disposable_database() as db, db.transaction():
            # A temporary table shadows canonical transactions on this connection.
            # The live tables, blockchain, Kafka topics and evidence remain untouched.
            event = db.execute("""
                SELECT t.*,a.alert_id
                FROM transactions t
                JOIN alerts a USING (event_id,revision)
                JOIN audit_proofs p USING (alert_id)
                WHERE p.status='CONFIRMED'
                LIMIT 1
            """).fetchone()
            self.assertIsNotNone(event)
            db.execute(
                sql.SQL("""
                CREATE TEMP TABLE transactions ON COMMIT DROP AS
                SELECT * FROM {}.transactions WHERE event_id=%s
            """).format(sql.Identifier(schema())),
                (event["event_id"],),
            )
            db.execute(
                "UPDATE pg_temp.transactions SET revision=revision+1,block_hash=%s",
                ("0x" + "11" * 32,),
            )
            current = store.transaction(db, event["event_id"])
            former = store.transaction(db, event["event_id"], event["revision"])
            self.assertEqual(current["revision"], event["revision"] + 1)
            self.assertTrue(current["canonical"])
            self.assertFalse(former["canonical"])
            self.assertEqual(former["amount_raw"], str(event["amount_raw"]))
            proof = store.proof(db, event["alert_id"])
            self.assertEqual(proof["status"], "CONFIRMED")
            self.assertFalse(proof["canonical"])
            self.assertIsNotNone(proof["anchor_tx_hash"])
            old = store.page(
                db,
                store.PREDICTIONS,
                ["event_id=%s"],
                [event["event_id"]],
                "revision DESC",
                10,
                0,
            )["items"]
            self.assertEqual(len(old), 1)
            self.assertFalse(old[0]["canonical"])

    def test_active_simulation_exclusion_and_pending_job(self):
        with disposable_database() as db, db.transaction():
            # Recreate the actual table/index definitions in a private temporary schema.
            for table in (
                "simulation_runs",
                "simulation_runner",
                "simulation_transactions",
            ):
                db.execute(
                    sql.SQL("""
                    CREATE TEMP TABLE {} (LIKE {}.{} INCLUDING ALL) ON COMMIT DROP
                """).format(
                        sql.Identifier(table),
                        sql.Identifier(schema()),
                        sql.Identifier(table),
                    )
                )
            with self.assertRaises(simulations.RunnerUnavailable):
                simulations.launch(db, "S5")
            db.execute("INSERT INTO pg_temp.simulation_runner VALUES (true,clock_timestamp())")
            first = simulations.launch(db, "S5")
            self.assertEqual(first["status"], "QUEUED")
            self.assertEqual(first["planned_transactions"], 9)
            with self.assertRaises(simulations.Busy):
                simulations.launch(db, "S1")
            self.assertIsNone(store.simulation(db, uuid4()))
            db.execute(
                "UPDATE pg_temp.simulation_runs SET status='FAILED' WHERE run_id=%s",
                (first["run_id"],),
            )
            second = simulations.launch(db, "S1")
            self.assertNotEqual(first["run_id"], second["run_id"])
            self.assertEqual(second["planned_transactions"], 3)
