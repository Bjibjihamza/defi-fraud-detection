from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from requests.exceptions import ConnectionError

from audit.blockchain_writer import confirm_job
from audit.proof_generator import (
    EvidenceConflict,
    alert_identity,
    digest_hex,
    event_identity,
    json_bytes,
    save_evidence,
)
from audit.verifier import compare_files, verify_evidence
from audit.registry import ProofObservationPending, proof_receipt
from processing.inference_worker import enriched_event


class EvidenceTests(TestCase):
    def setUp(self):
        self.alert_id = alert_identity("31337:0xabc:1", "v2", 0, "0xblock")
        self.document = {
            "alert_id": self.alert_id,
            "event_id": "31337:0xabc:1",
            "tx_hash": "0xabc",
            "chain_id": 31337,
            "block_number": 5,
            "amount_raw": "199",
        }

    def test_evidence_is_exact_immutable_utf8(self):
        self.assertNotEqual(
            self.alert_id, alert_identity(self.document["event_id"], "v2", 1, "0xblock")
        )
        self.assertEqual(json_bytes({"b": "é", "a": 1}), b'{"a":1,"b":"\xc3\xa9"}\n')
        with TemporaryDirectory() as work:
            root = Path(work)
            path, digest = save_evidence(root, self.document)
            self.assertEqual(digest, digest_hex((root / path).read_bytes()))
            self.assertEqual(
                save_evidence(root, dict(reversed(list(self.document.items())))),
                (path, digest),
            )
            with self.assertRaises(EvidenceConflict):
                save_evidence(root, self.document | {"amount_raw": "198"})
            mutated = root / "changed.json"
            mutated.write_bytes(
                (root / path).read_bytes().replace(b'"199"', b'"198"', 1)
            )
            self.assertGreater(compare_files(root / path, mutated)["different_bits"], 0)
            self.assertEqual((root / path).read_bytes(), json_bytes(self.document))

    def test_verification_statuses(self):
        with TemporaryDirectory() as work:
            path = Path(work) / "sample.json"
            path.write_bytes(json_bytes(self.document))
            chain, registry = Mock(), Mock()
            chain.eth.block_number = 8
            receipt = Mock(blockNumber=8, transactionHash=b"\x04" * 32)
            entry = (
                bytes.fromhex(event_identity(self.document["event_id"])[2:]),
                bytes.fromhex(digest_hex(path.read_bytes())[2:]),
                "0xauditor",
            )
            with (
                patch("audit.verifier.proof_entry", return_value=entry),
                patch("audit.verifier.proof_receipt", return_value=receipt),
            ):
                self.assertEqual(
                    verify_evidence(path, chain, registry, 1)["status"], "VERIFIED"
                )
                self.assertEqual(
                    verify_evidence(path, chain, registry, 1, confirmations=1)[
                        "status"
                    ],
                    "PENDING",
                )
                path.write_bytes(path.read_bytes().replace(b'"199"', b'"198"', 1))
                self.assertEqual(
                    verify_evidence(path, chain, registry, 1)["status"], "MISMATCH"
                )
            with patch("audit.verifier.proof_entry", return_value=None):
                self.assertEqual(
                    verify_evidence(path, chain, registry, 1)["status"], "MISSING"
                )
                self.assertEqual(
                    verify_evidence(path, chain, registry, 1, queued=True)["status"],
                    "PENDING",
                )
            with patch("audit.verifier.proof_entry", side_effect=ConnectionError):
                self.assertEqual(
                    verify_evidence(path, chain, registry, 1)["status"], "UNAVAILABLE"
                )

    def test_receipt_visible_after_missing_proof_is_retryable(self):
        digest = digest_hex(json_bytes(self.document))
        row = self.document | {
            "digest": digest,
            "evidence_file": "sample.json",
            "anchor_tx_hash": "0x1234",
        }
        chain, registry, db = Mock(), Mock(), Mock()
        chain.eth.block_number = 9
        receipt = Mock(status=1, blockNumber=8, blockHash=b"\x01" * 32)
        entry = (
            bytes.fromhex(event_identity(row["event_id"])[2:]),
            bytes.fromhex(digest[2:]),
            "auditor",
        )
        with (
            patch(
                "audit.blockchain_writer.evidence_document", return_value=self.document
            ),
            patch(
                "audit.blockchain_writer.save_evidence",
                return_value=("sample.json", digest),
            ),
            patch("audit.blockchain_writer.proof_entry", side_effect=[None, entry]),
            patch("audit.blockchain_writer.receipt_for", return_value=receipt),
            patch("audit.blockchain_writer.block_matches", return_value=True),
            patch("audit.blockchain_writer.proof_receipt", return_value=receipt),
            patch("audit.blockchain_writer.persist_receipt") as persist,
        ):
            with self.assertRaises(ProofObservationPending):
                confirm_job(db, chain, registry, 1, "auditor", row, 0, 2)
            self.assertFalse(db.execute.called)
            confirm_job(db, chain, registry, 1, "auditor", row, 0, 2)
            persist.assert_called_once_with(db, row, receipt, True, 2)
            self.assertFalse(registry.functions.anchorProof.called)

    def test_registry_log_temporarily_absent_is_retryable(self):
        registry = Mock()
        registry.events.ProofAnchored.return_value.get_logs.return_value = []
        with self.assertRaises(ProofObservationPending):
            proof_receipt(
                Mock(), registry, 1, self.alert_id, (b"event", b"digest", "auditor")
            )


class InferenceSchemaTests(TestCase):
    def test_live_event_and_invalid_identity(self):
        tx_hash = "0x" + "a" * 64
        actor = "0x" + "1" * 40
        event_id = f"31337:{tx_hash}:0"
        row = {
            "schema_version": 1,
            "kind": "upsert",
            "chain_id": 31337,
            "tx_hash": tx_hash,
            "block_number": 2,
            "block_hash": "0x" + "b" * 64,
            "log_index": 0,
            "tx_index": 0,
            "block_timestamp": datetime(2026, 1, 1, tzinfo=UTC)
            .isoformat()
            .replace("+00:00", "Z"),
            "contract_address": "0x" + "2" * 40,
            "operation": "PAYMENT",
            "actor": actor,
            "recipient": "0x" + "3" * 40,
            "amount_raw": "1",
            "loan_id": None,
            "remaining_debt_raw": None,
            "revision": 0,
            "context_missing": True,
            "session": None,
            "event_id": event_id,
            "message_id": f"enriched:{event_id}:0",
            "features": {
                "amount": 1.0,
                "tx_count_1min": 0,
                "tx_count_1h": 0,
                "avg_amount": None,
                "amount_ratio": None,
                "unique_recipients": 0,
                "new_recipient": True,
                "time_since_last_tx": None,
                "active_loans": 0,
                "operation_type": 0,
                "history_missing": True,
            },
        }
        key = f"31337:{actor}".encode()
        self.assertEqual(enriched_event(row, key).event_id, event_id)
        with self.assertRaises(ValueError):
            enriched_event(row | {"event_id": "other"}, key)
        with self.assertRaises(ValueError):
            enriched_event(row | {"features": row["features"] | {"label": 1}}, key)
        with self.assertRaises(ValueError):
            enriched_event(
                row | {"features": row["features"] | {"operation_type": 1}}, key
            )
