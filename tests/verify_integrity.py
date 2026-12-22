"""Verify every stored record against the chain, Kafka and the saved evidence. Read-only.

Run with tests/verify_live.sh audit-worker verify_integrity. The audit worker mounts the
evidence files. Nothing is repaired or written.
"""

import json
from collections import Counter
from pathlib import Path
from uuid import uuid4

from confluent_kafka import Consumer, TopicPartition
from web3 import Web3
from web3.logs import DISCARD

from audit.proof_generator import alert_identity, evidence_document, json_bytes
from audit.verifier import verify_evidence
from ingestion.runtime import kafka_config, settings, topic
from simulator.local_chain import connect, identifier, load_deployment
from tests.database_access import read_only_database

MODEL = "random_forest-v2-2d1e66f40d4c"
THRESHOLDS = (95, 99)
OPERATIONS = {
    "Payment": "PAYMENT",
    "LoanIssued": "LOAN_ISSUED",
    "LoanRepaid": "LOAN_REPAID",
}


def kafka_records(name):
    consumer = Consumer(
        kafka_config()
        | {"group.id": f"integrity-{uuid4()}", "enable.auto.commit": False}
    )
    try:
        partition = TopicPartition(topic(name), 0)
        low, high = consumer.get_watermark_offsets(partition, timeout=5)
        partition.offset = low
        consumer.assign([partition])
        records = []
        while low < high:
            message = consumer.poll(5)
            assert message is not None and not message.error(), (name, message)
            records.append(json.loads(message.value()))
            low = message.offset() + 1
        return records
    finally:
        consumer.close()


def text(value):
    return None if value is None else str(value)


def main():
    web3 = connect()
    manifest, contracts = load_deployment(web3, identifier(settings()))
    platform = contracts["DeFiPlatform"]
    chain = {}
    for name, operation in OPERATIONS.items():
        for log in getattr(platform.events, name)().get_logs(from_block=0):
            args, tx_hash = log["args"], Web3.to_hex(log["transactionHash"])
            chain[f"{web3.eth.chain_id}:{tx_hash}:{log['logIndex']}"] = {
                "tx_hash": tx_hash,
                "log_index": log["logIndex"],
                "tx_index": log["transactionIndex"],
                "block_number": log["blockNumber"],
                "block_hash": Web3.to_hex(log["blockHash"]),
                "timestamp": web3.eth.get_block(log["blockNumber"])["timestamp"],
                "operation": operation,
                "actor": next(iter(args.values())).lower(),
                "recipient": args["recipient"].lower() if "recipient" in args else None,
                "amount_raw": str(args["amount"]),
                "loan_id": text(args.get("loanId")),
                "remaining_debt_raw": text(args.get("remainingDebt")),
            }

    with read_only_database() as db:

        def table(query):
            return db.execute(query).fetchall()

        transactions = {r["event_id"]: r for r in table("SELECT * FROM transactions")}
        enriched = {r["event_id"]: r for r in table("SELECT * FROM enriched_transactions")}
        snapshots = {r["event_id"]: r for r in table("SELECT * FROM prediction_events")}
        predictions = {r["event_id"]: r for r in table("SELECT * FROM predictions")}
        alerts = {r["event_id"]: r for r in table("SELECT * FROM alerts")}
        proofs = {r["alert_id"]: r for r in table("SELECT * FROM audit_proofs")}
        loans = {str(r["loan_id"]): r for r in table("SELECT * FROM loans")}
        sessions = {r["tx_hash"]: r for r in table("SELECT * FROM sessions")}
        orphaned = table("SELECT count(*) AS n FROM orphaned_transactions")[0]["n"]
        prediction_rows = table("SELECT count(*) AS n FROM predictions")[0]["n"]

    # Chain = transactions = enriched = predictions, with no extra or missing event.
    assert chain.keys() == transactions.keys() == enriched.keys() == predictions.keys()
    assert snapshots.keys() == chain.keys() and prediction_rows == len(chain)
    for event_id, expected in chain.items():
        row = transactions[event_id]
        actual = {key: row[key] for key in expected if key != "timestamp"}
        for key in ("amount_raw", "loan_id", "remaining_debt_raw"):
            actual[key] = text(actual[key])
        actual["timestamp"] = int(row["block_timestamp"].timestamp())
        assert actual == expected, event_id
        assert row["contract_address"] == platform.address.lower(), event_id
        assert row["received_at"] < row["context_deadline"], event_id
        assert row["received_at"] < enriched[event_id]["enriched_at"], event_id

    onchain = {
        f"{r['chain_id']}:{r['tx_hash']}:{r['log_index']}": r
        for r in kafka_records("transactions.onchain")
        if r["kind"] == "event"
    }
    stream = {}
    for record in kafka_records("transactions.enriched"):
        if record["kind"] == "upsert":
            stream[record["event_id"]] = record
        else:
            stream.pop(record["event_id"], None)
    assert onchain.keys() == stream.keys() == chain.keys()
    for event_id, record in stream.items():
        row, features = transactions[event_id], enriched[event_id]
        for source in (record, onchain[event_id], snapshots[event_id]["event_snapshot"]):
            for key in ("tx_hash", "block_hash", "block_number", "operation", "actor",
                        "recipient", "revision", "amount_raw"):
                wanted = text(row[key]) if key == "amount_raw" else row[key]
                assert source[key] == wanted, (event_id, key)
        assert features["features"] == record["features"], event_id
        assert features["context_missing"] == record["context_missing"], event_id
        if record["session"]:
            stored = sessions[row["tx_hash"]]["session_id"]
            assert stored == record["session"]["session_id"], event_id

    low, high = THRESHOLDS
    for event_id, row in predictions.items():
        assert row["features"] == stream[event_id]["features"], event_id
        assert row["model_version"] == MODEL and row["retracted_at"] is None, event_id
        limits = row["elevated_threshold"], row["critical_threshold"]
        assert limits == THRESHOLDS, (event_id, limits)
        score = row["risk_score"]
        severity = (
            "CRITICAL" if score >= high else "ELEVATED" if score >= low else "NORMAL"
        )
        assert row["severity"] == severity, event_id
        assert (event_id in alerts) == (severity != "NORMAL"), event_id
        if event_id in alerts:
            alert = alerts[event_id]
            assert alert["severity"] == severity, event_id
            assert alert["alert_id"] == alert_identity(
                event_id, MODEL, row["revision"], transactions[event_id]["block_hash"]
            ), event_id

    # Rebuild loans from events, then compare with PostgreSQL and the contract.
    rebuilt = {}
    for event in sorted(chain.values(), key=lambda e: (e["block_number"], e["log_index"])):
        if event["operation"] == "LOAN_ISSUED":
            amount = int(event["amount_raw"])
            rebuilt[event["loan_id"]] = [event["actor"], amount, amount]
        elif event["operation"] == "LOAN_REPAID":
            loan = rebuilt[event["loan_id"]]
            loan[2] -= int(event["amount_raw"])
            assert str(loan[2]) == event["remaining_debt_raw"], event["loan_id"]
    assert loans.keys() == rebuilt.keys()
    for loan_id, (borrower, principal, debt) in rebuilt.items():
        row = loans[loan_id]
        assert (row["borrower"], row["principal"], row["remaining_debt"]) == (
            borrower, principal, debt,
        ), loan_id
        onchain_loan = [str(v).lower() for v in platform.functions.getLoan(int(loan_id)).call()]
        assert borrower in onchain_loan and str(debt) in onchain_loan, loan_id

    # The registry, the anchor receipt, the file and the database must all agree.
    critical = {a["alert_id"]: e for e, a in alerts.items() if a["severity"] == "CRITICAL"}
    assert critical.keys() == proofs.keys()
    first_block = manifest["contracts"]["AuditRegistry"]["block_number"]
    for alert_id, event_id in critical.items():
        proof = proofs[alert_id]
        assert proof["status"] == "CONFIRMED" and not proof["anchor_orphaned_at"], alert_id
        path = Path("data/evidence") / proof["evidence_file"]
        result = verify_evidence(path, web3, contracts["AuditRegistry"], first_block)
        assert result["status"] == "VERIFIED", result
        assert result["registry_digest"] == proof["digest"], alert_id
        assert result["anchor_tx_hash"] == proof["anchor_tx_hash"], alert_id
        assert result["anchor_block"] == proof["anchor_block"], alert_id
        document = evidence_document(
            predictions[event_id]
            | {"alert_id": alert_id, "event_snapshot": snapshots[event_id]["event_snapshot"]}
        )
        assert path.read_bytes() == json_bytes(document), alert_id

    print(
        json.dumps(
            {
                "status": "ok",
                "events": len(chain),
                "enriched": len(enriched),
                "predictions": len(predictions),
                "severities": Counter(p["severity"] for p in predictions.values()),
                "alerts": len(alerts),
                "loans": len(loans),
                "active_loans": sum(debt > 0 for _, _, debt in rebuilt.values()),
                "verified_proofs": len(critical),
                "orphaned_events": orphaned,
                "model": MODEL,
                "thresholds": THRESHOLDS,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
