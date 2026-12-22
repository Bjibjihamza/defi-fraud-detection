"""Reconcile Lab receipts, Kafka records, and PostgreSQL projections by transaction hash."""

import argparse
import json
from pathlib import Path
from uuid import uuid4

from confluent_kafka import Consumer, TopicPartition
from web3 import Web3
from web3.logs import DISCARD

from audit.proof_generator import event_identity
from backend.lab_chain import lab_chain
from ingestion.runtime import kafka_config, topic
from tests.database_access import read_only_database


def kafka_records(name, wanted):
    consumer = Consumer(
        kafka_config()
        | {
            "group.id": f"lab-verification-{uuid4()}",
            "enable.auto.commit": False,
        }
    )
    try:
        partition = TopicPartition(topic(name), 0)
        low, high = consumer.get_watermark_offsets(partition, timeout=5)
        partition.offset = max(low, high - 2000)
        consumer.assign([partition])
        records = {}
        while wanted - records.keys():
            message = consumer.poll(5)
            assert message is not None and not message.error(), (
                name,
                wanted - records.keys(),
            )
            value = json.loads(message.value())
            if value.get("tx_hash") in wanted:
                records[value["tx_hash"]] = value
            if message.offset() + 1 >= high:
                break
        assert records.keys() == wanted, (name, wanted - records.keys())
        return records
    finally:
        consumer.close()


def reconcile(path):
    report = json.loads(path.read_text())
    steps = {
        step["tx_hash"]: step
        for run in report["runs"]
        for step in run["steps"]
        if step["tx_hash"]
    }
    wanted = set(steps)
    onchain, offchain, enriched = (
        kafka_records(name, wanted)
        for name in (
            "transactions.onchain",
            "transactions.offchain",
            "transactions.enriched",
        )
    )
    web3, _, contracts = lab_chain()
    proofs = 0
    with read_only_database() as db:
        for tx_hash, step in steps.items():
            chain, session, value = (
                onchain[tx_hash],
                offchain[tx_hash],
                enriched[tx_hash],
            )
            assert (
                chain["block_number"] == step["block_number"]
                and chain["amount_raw"] == step["amount_raw"]
            )
            assert (
                chain["operation"] == step["operation"]
                and chain["actor"] == step["actor"]
            )
            assert session["session_id"] == value["session"]["session_id"]
            assert (
                value["context_missing"] is False
                and value["event_id"] == step["event_id"]
            )
            assert not (
                {"expected_label", "scenario", "ground_truth"}
                & (value.keys() | session.keys() | value["features"].keys())
            )
            assert (
                db.execute(
                    """
                SELECT count(*) AS n FROM predictions p
                JOIN transactions t USING (event_id,revision) JOIN sessions s USING (chain_id,tx_hash)
                WHERE t.event_id=%s AND s.session_id=%s AND p.retracted_at IS NULL
            """,
                    (value["event_id"], session["session_id"]),
                ).fetchone()["n"]
                == 1
            )
            receipt = web3.eth.get_transaction_receipt(tx_hash)
            assert (
                receipt.status == 1
                and Web3.to_hex(receipt.blockHash) == chain["block_hash"]
            )
            assert any(
                log.logIndex == chain["log_index"]
                and log.address == contracts["DeFiPlatform"].address
                for log in receipt.logs
            )
            if step["proof"]:
                anchor = web3.eth.get_transaction_receipt(
                    step["proof"]["anchor_tx_hash"]
                )
                assert (
                    anchor.status == 1
                    and anchor.blockNumber == step["proof"]["anchor_block"]
                )
                registry = contracts["AuditRegistry"]
                alert_id = step["alert"]["alert_id"]
                stored = db.execute(
                    "SELECT digest FROM audit_proofs WHERE alert_id=%s", (alert_id,)
                ).fetchone()["digest"]
                (log,) = registry.events.ProofAnchored().process_receipt(
                    anchor, errors=DISCARD
                )
                assert log.address == registry.address
                assert (
                    Web3.to_hex(log.args.alertId) == alert_id
                    and Web3.to_hex(log.args.eventId)
                    == event_identity(step["event_id"])
                    and Web3.to_hex(log.args.digest) == stored
                )
                assert (
                    Web3.to_hex(registry.functions.getProof(alert_id).call()[1])
                    == stored
                )
                proofs += 1
    print(
        f"Reconciled {len(wanted)} Lab transactions across chain receipts, all three Kafka topics, PostgreSQL, and prediction rows; "
        f"{proofs} proofs match their anchoring receipts and registry entries"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    reconcile(parser.parse_args().report)
