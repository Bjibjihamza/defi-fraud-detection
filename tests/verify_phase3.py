"""Check live Kafka and PostgreSQL against an active simulator campaign."""

import argparse
import json
import time
from pathlib import Path

from confluent_kafka import Consumer, TopicPartition

from ingestion.runtime import kafka_config, topic
from ingestion.schemas import TOPICS, ENRICHED
from simulator.local_chain import identifier
from tests.database_access import read_only_database


def kafka_records(name):
    consumer = Consumer(
        kafka_config()
        | {"group.id": "phase3-verification", "enable.auto.commit": False}
    )
    try:
        partition = TopicPartition(topic(name), 0)
        low, high = consumer.get_watermark_offsets(partition, timeout=8)
        if low == high:
            return []
        consumer.assign([TopicPartition(topic(name), 0, low)])
        result = []
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            record = consumer.poll(0.25)
            if record is None:
                continue
            if record.error():
                raise RuntimeError(record.error())
            result.append(json.loads(record.value()))
            if record.offset() >= high - 1:
                return result
        raise TimeoutError(f"Could not read {name} through offset {high}")
    finally:
        consumer.close()


def verify(campaign_id):
    directory = Path("data/simulations") / campaign_id
    sessions = {
        row["tx_hash"]: row
        for row in (
            json.loads(line)
            for line in (directory / "sessions.jsonl").read_text().splitlines()
        )
    }
    assert sessions
    with read_only_database() as db:
        measured = db.execute(
            """
            SELECT t.event_id,t.tx_hash,t.log_index,t.block_number,t.block_hash,t.actor,t.operation,
                t.amount_raw,t.remaining_debt_raw,t.loan_id,e.features,e.context_missing
            FROM transactions t JOIN enriched_transactions e USING (event_id)
            WHERE tx_hash=ANY(%s)
            ORDER BY block_number,tx_index,log_index
            """,
            (list(sessions),),
        ).fetchall()
        assert len(measured) == len(sessions)
        assert all(not row["context_missing"] for row in measured)
        assert all(
            row["event_id"]
            == f"{sessions[row['tx_hash']]['chain_id']}:{row['tx_hash']}:{row['log_index']}"
            for row in measured
        )

        prior_report = directory / "verification.json"
        if prior_report.exists():
            reference = json.loads(prior_report.read_text())["events"]
            assert len(reference) == len(measured)
            for expected, row in zip(reference, measured, strict=True):
                for key in (
                    "tx_hash",
                    "log_index",
                    "block_number",
                    "block_hash",
                    "operation",
                    "loan_id",
                ):
                    assert expected[key] == row[key]
                assert expected["actor"].lower() == row["actor"]
                assert int(expected["amount_raw"]) == row["amount_raw"]
                assert expected.get("remaining_debt_raw") == (
                    str(row["remaining_debt_raw"])
                    if row["remaining_debt_raw"] is not None
                    else None
                )

        counts = {}
        for table in (
            "wallets",
            "sessions",
            "transactions",
            "loans",
            "enriched_transactions",
            "outbox",
            "checkpoints",
            "rejected_messages",
            "orphaned_transactions",
        ):
            counts[table] = db.execute(f"SELECT count(*) AS n FROM {table}").fetchone()[
                "n"
            ]
        latency = db.execute(
            """
            SELECT avg(extract(epoch FROM (e.enriched_at-t.received_at))*1000)::float AS avg_ms,
                percentile_cont(0.95) WITHIN GROUP
                    (ORDER BY extract(epoch FROM (e.enriched_at-t.received_at))*1000) AS p95_ms
            FROM transactions t JOIN enriched_transactions e USING (event_id) WHERE t.tx_hash=ANY(%s)
            """,
            (list(sessions),),
        ).fetchone()
        checkpoints = db.execute("SELECT * FROM checkpoints").fetchall()
        result = {name: kafka_records(name) for name in TOPICS}
        current = {}
        for record in result[ENRICHED]:
            assert not {"expected_label", "scenario", "ground_truth"}.intersection(
                record
            )
            assert not {"expected_label", "scenario"}.intersection(
                record.get("features", {})
            )
            assert not {"expected_label", "scenario"}.intersection(
                record.get("session") or {}
            )
            if record["kind"] == "retract":
                current.pop(record["event_id"], None)
            else:
                current[record["event_id"]] = record

        for row in measured:
            record = current[row["event_id"]]
            assert (
                record["features"] == row["features"] and not record["context_missing"]
            )
            assert record["amount_raw"] == str(row["amount_raw"])
            assert (
                record["session"]["session_id"]
                == sessions[row["tx_hash"]]["session_id"]
            )
        print(
            json.dumps(
                {
                    "campaign": campaign_id,
                    "matched_events": len(measured),
                    "database": counts,
                    "kafka": {name: len(records) for name, records in result.items()},
                    "ingest_to_enriched_latency": latency,
                    "checkpoints": checkpoints,
                    "sample": current[measured[0]["event_id"]],
                },
                indent=2,
            )
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--campaign", type=identifier, default="phase2-reference")
    verify(parser.parse_args().campaign)
