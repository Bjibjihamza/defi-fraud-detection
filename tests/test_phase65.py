"""Audit states that the live history does not contain, and evidence file access.

Run with tests/exercise_phase63_db.sh, which provides a disposable copy of the database.
Writes also name pg_temp explicitly and are rolled back, so they cannot reach real tables.
"""

import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from fastapi import HTTPException
from psycopg import sql
from requests.exceptions import ConnectionError

from audit.proof_generator import event_identity
from backend import api, audit_explorer, store
from ingestion.runtime import schema
from tests.database_access import disposable_database

LIST_DEFAULTS = {
    "limit": 100,
    "offset": 0,
    "sort": "requested",
    "direction": "desc",
    "scope": "all",
} | dict.fromkeys(
    "alert_id tx_hash anchor_tx_hash digest operation state start end".split()
)
TABLES = (
    "transactions",
    "predictions",
    "prediction_events",
    "alerts",
    "audit_proofs",
    "audit_attempts",
    "orphaned_transactions",
)


class AuditExplorerTest(TestCase):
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

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for target, name, value in (
            (store, "snapshot", shared),
            (audit_explorer, "EVIDENCE_ROOT", self.root),
        ):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.proof = self.list().items[0]
        self.id = self.proof.alert_id
        self.file = self.root / f"{self.id[2:]}.json"

    def list(self, **filters):
        return audit_explorer.ProofRecords.model_validate(
            audit_explorer.proofs(**LIST_DEFAULTS | filters)
        )

    def detail(self):
        return audit_explorer.ProofDetail.model_validate(
            audit_explorer.proof_detail(self.id)
        )

    def summary(self):
        return audit_explorer.Summary.model_validate(audit_explorer.summary())

    def change(self, assignments):
        """Change the selected proof in the temporary copy."""
        changed = self.db.execute(
            f"UPDATE pg_temp.audit_proofs SET {assignments} WHERE alert_id=%s",
            (self.id,),
        )
        self.assertEqual(changed.rowcount, 1)

    def status(self, function, *args):
        with self.assertRaises(HTTPException) as raised:
            function(*args)
        return raised.exception.status_code

    def test_unfinished_and_failed_anchors_are_separate_from_confirmed(self):
        total = self.summary().total
        clear = "anchor_tx_hash=NULL,anchor_block=NULL,anchor_block_hash=NULL,gas_used=NULL,confirmed_at=NULL"
        for assignments, state in (
            (f"status='PENDING',{clear}", "PENDING"),
            ("status='SUBMITTED'", "SUBMITTED"),
            ("status='FAILED',last_error='ConnectionError'", "FAILED"),
            ("last_error='ProofConflict',retryable=false", "CONFLICT"),
            ("last_error='EvidenceConflict'", "CONFLICT"),
            (
                "status='CONFIRMED',last_error=NULL,anchor_orphaned_at=now()",
                "ANCHOR_ORPHANED",
            ),
        ):
            with self.subTest(state=state):
                self.change(assignments)
                self.assertEqual([r.alert_id for r in self.list(state=[state]).items], [self.id])
                self.assertEqual(self.detail().proof.state, state)
                summary = self.summary()
                self.assertEqual(summary.states, {"CONFIRMED": total - 1, state: 1})
                # Only confirmed anchors are measured.
                self.assertEqual(summary.gas_used.count, total - 1)
                self.assertNotIn(self.id, [s.alert_id for s in summary.samples])

    def test_missing_times_stay_missing(self):
        self.change("status='PENDING',submitted_at=NULL,receipt_observed_at=NULL,confirmed_at=NULL,evidence_at=NULL")
        detail = self.detail()
        self.assertIsNone(detail.submitted_at)
        self.assertIsNone(detail.confirmed_at)
        self.assertIsNone(detail.evidence.recorded_at)
        # Proofs without a confirmation sort last both ways and match no period.
        for direction in ("asc", "desc"):
            last = self.list(sort="confirmed", direction=direction).items[-1]
            self.assertEqual(last.alert_id, self.id)
        start = self.proof.requested_at.replace(year=2000)
        self.assertNotIn(self.id, [r.alert_id for r in self.list(start=start).items])

    def test_empty_history(self):
        self.db.execute("DELETE FROM pg_temp.audit_proofs")
        self.db.execute("DELETE FROM pg_temp.audit_attempts")
        summary = self.summary()
        self.assertEqual((summary.total, summary.total_gas, summary.samples), (0, 0, []))
        self.assertIsNone(summary.gas_used.mean)
        self.assertEqual(self.list().total, 0)
        self.assertEqual(self.status(audit_explorer.proof_detail, self.id), 404)

    def test_reorganized_event_keeps_its_proof_as_historical(self):
        self.db.execute(
            """
            INSERT INTO pg_temp.orphaned_transactions
            SELECT event_id,revision,block_hash,now() FROM pg_temp.transactions WHERE event_id=%s
            """,
            (self.proof.event_id,),
        )
        self.db.execute(
            "UPDATE pg_temp.alerts SET retracted_at=now() WHERE alert_id=%s", (self.id,)
        )
        self.db.execute(
            "UPDATE pg_temp.transactions SET revision=revision+1,block_hash=%s WHERE event_id=%s",
            ("0x" + "11" * 32, self.proof.event_id),
        )
        historical = self.list(scope="historical")
        self.assertEqual([r.alert_id for r in historical.items], [self.id])
        self.assertNotIn(self.id, [r.alert_id for r in self.list(scope="canonical").items])
        self.assertEqual(self.summary().historical, 1)
        detail = self.detail()
        self.assertFalse(detail.proof.canonical)
        self.assertFalse(detail.transaction.canonical)
        self.assertEqual(detail.transaction.revision, self.proof.revision)
        self.assertIsNotNone(detail.retracted_at)

    def test_evidence_bytes_are_returned_unchanged(self):
        # Not valid JSON on purpose: the endpoint must not parse or rewrite anything.
        content = b'\xef\xbb\xbf{ "b":1.0,\r\n "a":2 }\xff  \n'
        self.file.write_bytes(content)
        reply = audit_explorer.evidence(self.id)
        self.assertEqual(reply.body, content)
        self.assertEqual(reply.headers["x-content-type-options"], "nosniff")
        self.assertTrue(reply.headers["content-disposition"].startswith("attachment;"))
        self.assertEqual(self.detail().evidence.size, len(content))

    def test_unsafe_or_missing_evidence_is_refused(self):
        read = audit_explorer.evidence
        self.assertEqual(self.status(read, self.id), 404)
        self.assertFalse(self.detail().evidence.available)
        # A file without a proof record is never served.
        (self.root / f"{'0' * 64}.json").write_bytes(b"{}")
        self.assertEqual(self.status(read, "0x" + "0" * 64), 404)
        secret = self.root / "secret"
        secret.write_bytes(b"secret")
        self.file.symlink_to(secret)
        self.assertEqual(self.status(read, self.id), 503)
        self.file.unlink()
        self.file.mkdir()
        self.assertEqual(self.status(read, self.id), 503)
        self.file.rmdir()
        os.mkfifo(self.file)
        self.assertEqual(self.status(read, self.id), 503)
        self.file.unlink()
        self.file.write_bytes(b"x" * (audit_explorer.MAX_EVIDENCE + 1))
        self.assertEqual(self.status(read, self.id), 503)
        self.assertFalse(self.detail().evidence.available)

    def test_chain_view_reports_missing_different_and_unavailable(self):
        eth = SimpleNamespace(block_number=9)
        registry = SimpleNamespace(address="0x" + "AB" * 20)
        manifest = {"chain_id": 31337}
        chain = SimpleNamespace(eth=eth), manifest, {"AuditRegistry": registry}
        entry = bytes.fromhex(event_identity(self.proof.event_id)[2:]), b"\1" * 32, "0x" + "CD" * 20
        with (
            patch.object(audit_explorer, "lab_chain", return_value=chain),
            patch.object(audit_explorer, "receipt_for", return_value=None),
            patch.object(audit_explorer, "proof_entry", return_value=None) as found,
        ):
            missing = audit_explorer.LiveProof.model_validate(audit_explorer.live_proof(self.id))
            self.assertIsNone(missing.registry)
            self.assertIsNone(missing.receipt)
            found.return_value = entry
            other = audit_explorer.LiveProof.model_validate(audit_explorer.live_proof(self.id))
            self.assertFalse(other.registry.digest_matches_record)
            self.assertTrue(other.registry.event_matches_record)
        with patch.object(audit_explorer, "lab_chain", side_effect=ConnectionError("secret")):
            with self.assertRaises(HTTPException) as raised:
                audit_explorer.live_proof(self.id)
            self.assertEqual(raised.exception.status_code, 503)
            self.assertNotIn("secret", raised.exception.detail)

    def test_verifier_never_succeeds_without_a_registry_answer(self):
        content = b"{}"
        contracts = {"AuditRegistry": object()}
        manifest = {"contracts": {"AuditRegistry": {"block_number": 1}}}
        with (
            patch.object(api, "settings", return_value={}),
            patch.object(api, "identifier", return_value="x"),
            patch.object(api, "local_chain", return_value=object()) as chain,
            patch.object(api, "load_deployment", return_value=(manifest, contracts)),
            patch("audit.verifier.proof_entry", return_value=None) as entry,
        ):
            self.assertEqual(api.verification(self.id, content)["status"], "MISSING")
            self.change("status='PENDING'")
            self.assertEqual(api.verification(self.id, content)["status"], "PENDING")
            entry.side_effect = ConnectionError
            self.assertEqual(api.verification(self.id, content)["status"], "UNAVAILABLE")
            chain.side_effect = ConnectionError
            self.assertEqual(api.verification(self.id, content)["status"], "UNAVAILABLE")
