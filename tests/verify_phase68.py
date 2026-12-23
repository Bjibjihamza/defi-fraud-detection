"""Trace transactions through every stage, or score every stored event again. Read-only.

  tests/verify_live.sh audit-worker verify_phase68 <tx hash> ...   prints one JSON trace per hash
  tests/verify_live.sh ml-worker verify_phase68 --rescore          compares scores with the frozen model

Kafka is read by position. No group is created and no offset is committed. verify_integrity
already compares every record with every source. This module reports single transactions, and
adds the one thing it cannot do: running the model.
"""

import argparse
import json
from pathlib import Path

from tests.database_access import read_only_database


def rescore():
    from processing.inference_worker import approved_model, predict

    artifact = approved_model()  # Refuses a file with another SHA-256.
    with read_only_database() as db:
        rows = db.execute("""SELECT p.event_id, p.risk_score, p.severity, p.features, t.operation
            FROM predictions p JOIN transactions t USING (event_id, revision)""").fetchall()
    for row in rows:
        again = predict(artifact, {"schema_version": 1, "kind": "upsert", "operation": row["operation"], "features": row["features"]})
        assert (again["risk_score"], again["severity"]) == (row["risk_score"], row["severity"]), (row["event_id"], again)
    print(f"{len(rows)} stored scores and severities equal a new run of the frozen model")


def trace(hashes):
    from web3 import Web3
    from web3.logs import DISCARD

    from audit.verifier import verify_evidence
    from ingestion.runtime import settings
    from simulator.local_chain import connect, identifier, load_deployment
    from tests.verify_integrity import kafka_records

    web3 = connect()
    manifest, contracts = load_deployment(web3, identifier(settings()))
    first = manifest["contracts"]["AuditRegistry"]["block_number"]
    streams = {name: kafka_records(name) for name in (
        "transactions.onchain", "transactions.offchain", "transactions.enriched", "alerts.critical")}  # fmt: skip
    for tx_hash in hashes:
        receipt = web3.eth.get_transaction_receipt(tx_hash)
        events = [log for name in ("Payment", "LoanIssued", "LoanRepaid")
                  for log in getattr(contracts["DeFiPlatform"].events, name)().process_receipt(receipt, errors=DISCARD)]  # fmt: skip
        (log,) = events
        event_id = f"{web3.eth.chain_id}:{tx_hash}:{log['logIndex']}"
        (onchain,), (session,), (enriched,) = ([r for r in streams[name] if r.get("tx_hash") == tx_hash] for name in list(streams)[:3])
        assert receipt["status"] == 1 and onchain["block_hash"] == Web3.to_hex(receipt["blockHash"])
        assert onchain["amount_raw"] == enriched["amount_raw"] == str(log["args"]["amount"])
        assert session["session_id"] == enriched["session"]["session_id"] and enriched["event_id"] == event_id
        with read_only_database() as db:
            row = db.execute("""SELECT p.*, a.alert_id, a.severity AS alert_severity, x.status AS proof_status, x.digest,
                    x.anchor_tx_hash, x.anchor_block, x.evidence_file
                FROM predictions p LEFT JOIN alerts a USING (event_id, revision, model_version)
                LEFT JOIN audit_proofs x USING (alert_id) WHERE p.event_id=%s""", (event_id,)).fetchone()  # fmt: skip
        assert row["features"] == enriched["features"]
        published = [r for r in streams["alerts.critical"] if r["event_id"] == event_id]
        assert len(published) == (row["severity"] == "CRITICAL")
        proof = None
        if row["proof_status"]:
            result = verify_evidence(Path("data/evidence") / row["evidence_file"], web3, contracts["AuditRegistry"], first)
            assert result["status"] == "VERIFIED", result
            proof = {key: row[key] for key in ("alert_id", "proof_status", "digest", "anchor_tx_hash", "anchor_block")} | {"verified_now": result["status"]}
        print(json.dumps({
            "tx_hash": tx_hash, "receipt": {"status": 1, "block": receipt["blockNumber"], "gas_used": receipt["gasUsed"]},
            "solidity_event": {"name": log["event"], "log_index": log["logIndex"], "arguments": {k: str(v) for k, v in log["args"].items()}},
            "kafka": {"onchain": onchain["message_id"] if "message_id" in onchain else event_id, "session_id": session["session_id"], "enriched": enriched["message_id"], "critical_alert_messages": len(published)},
            "features": enriched["features"], "risk_score": row["risk_score"], "severity": row["severity"], "alert_id": row["alert_id"], "proof": proof,
        }, indent=1))  # fmt: skip


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("hashes", nargs="*")
    parser.add_argument("--rescore", action="store_true")
    args = parser.parse_args()
    rescore() if args.rescore else trace(args.hashes)
