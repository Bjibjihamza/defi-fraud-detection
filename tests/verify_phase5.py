"""Reconcile live predictions, exact evidence bytes, and on-chain receipts."""

import json
from pathlib import Path

from web3 import Web3

from audit.proof_generator import digest_hex, evidence_document, json_bytes
from audit.verifier import compare_files, verify_evidence
from ingestion.runtime import settings
from simulator.local_chain import connect, identifier, load_deployment
from tests.database_access import read_only_database


def verify():
    web3 = connect()
    manifest, contracts = load_deployment(web3, identifier(settings()))
    registry = contracts["AuditRegistry"]
    first_block = manifest["contracts"]["AuditRegistry"]["block_number"]
    root = Path("data/evidence")
    with read_only_database() as db:
        counts = {
            row["severity"]: row["count"]
            for row in db.execute(
                "SELECT severity,count(*) FROM predictions WHERE retracted_at IS NULL GROUP BY severity"
            )
        }
        assert db.execute(
            "SELECT count(*) AS count FROM enriched_transactions"
        ).fetchone()["count"] == sum(counts.values())
        expected = {
            row["event_id"]: row
            for row in (
                json.loads(line)
                for line in Path("/verification/phase4-predictions.jsonl")
                .read_text()
                .splitlines()
            )
        }
        queried = db.execute(
            "SELECT event_id,model_version,risk_score,severity FROM predictions WHERE retracted_at IS NULL"
        ).fetchall()
        verified = 0
        for row in queried:
            if row["event_id"] in expected:
                assert row == expected[row["event_id"]]
                verified += 1
        assert verified == 43, verified
        rows = db.execute("""
            SELECT p.*,a.event_id,a.revision,a.model_version,a.severity,e.event_snapshot,
                v.scored_at,v.risk_score,v.features,v.critical_threshold
            FROM audit_proofs p JOIN alerts a USING (alert_id)
            JOIN prediction_events e USING (event_id,revision)
            JOIN predictions v USING (event_id,revision,model_version)
            WHERE p.status='CONFIRMED' AND p.anchor_orphaned_at IS NULL AND a.retracted_at IS NULL
            ORDER BY p.anchor_block
        """).fetchall()
        assert len(rows) == counts["CRITICAL"]
        for row in rows:
            path = root / row["evidence_file"]
            assert path.read_bytes() == json_bytes(evidence_document(row))
            assert digest_hex(path.read_bytes()) == row["digest"]
            result = verify_evidence(path, web3, registry, first_block)
            assert result["status"] == "VERIFIED"
            assert (
                result["anchor_tx_hash"] == row["anchor_tx_hash"]
                and result["anchor_block"] == row["anchor_block"]
            )
            receipt = web3.eth.get_transaction_receipt(row["anchor_tx_hash"])
            assert (
                row["gas_used"] == receipt.gasUsed
                and row["effective_gas_price"] == receipt.effectiveGasPrice
            )
            assert row["issuer"] == manifest["auditor"] == receipt["from"]
            assert row["anchor_block_hash"] == Web3.to_hex(receipt.blockHash)
            attempt = db.execute(
                "SELECT * FROM audit_attempts WHERE tx_hash=%s",
                (row["anchor_tx_hash"],),
            ).fetchone()
            assert attempt["receipt_status"] == 1 and attempt["orphaned_at"] is None
            assert attempt["alert_id"] == row["alert_id"]
            assert attempt["block_number"] == row["anchor_block"]
            assert attempt["block_hash"] == row["anchor_block_hash"]
            assert attempt["gas_used"] == row["gas_used"]
            assert attempt["effective_gas_price"] == row["effective_gas_price"]
            source = row["event_snapshot"]
            original_receipt = web3.eth.get_transaction_receipt(source["tx_hash"])
            assert (
                original_receipt.status == 1
                and original_receipt.blockNumber == source["block_number"]
            )
            assert Web3.to_hex(original_receipt.blockHash) == source["block_hash"]
            assert any(
                log.logIndex == source["log_index"]
                and log.address.lower() == source["contract_address"]
                for log in original_receipt.logs
            )

        row = rows[0]
        original = root / row["evidence_file"]
        content = original.read_bytes()
        raw = row["event_snapshot"]["amount_raw"]
        alternatives = root / "verification"
        alternatives.mkdir(exist_ok=True)
        changed = alternatives / "one_digit_changed.json"
        new_digit = "4" if raw[-1] == "5" else "5"
        changed.write_bytes(
            content.replace(
                f'"amount_raw":"{raw}"'.encode(),
                f'"amount_raw":"{raw[:-1]}{new_digit}"'.encode(),
                1,
            )
        )
        assert len(content) == len(changed.read_bytes())
        assert (
            sum(a != b for a, b in zip(content, changed.read_bytes(), strict=True)) == 1
        )
        results = {
            "original": verify_evidence(original, web3, registry, first_block),
            "modified": verify_evidence(changed, web3, registry, first_block),
            "missing": verify_evidence(
                original, web3, registry, first_block, alert_id="0x" + "f" * 64
            ),
            "pending": verify_evidence(
                original, web3, registry, first_block, confirmations=1000
            ),
        }
        assert [item["status"] for item in results.values()] == [
            "VERIFIED",
            "MISMATCH",
            "MISSING",
            "PENDING",
        ]
        print(
            json.dumps(
                {
                    "phase4_predictions_matched": verified,
                    "predictions": counts,
                    "proofs": [
                        {
                            "alert_id": row["alert_id"],
                            "tx_hash": row["anchor_tx_hash"],
                            "block": row["anchor_block"],
                            "gas": row["gas_used"],
                            "effective_gas_price_wei": int(row["effective_gas_price"]),
                        }
                        for row in rows
                    ],
                    "verification": results,
                    "avalanche": compare_files(original, changed),
                },
                indent=2,
            )
        )


if __name__ == "__main__":
    verify()
