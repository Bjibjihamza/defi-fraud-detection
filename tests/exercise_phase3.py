"""Exercise a dedicated Kafka topic prefix and PostgreSQL schema with the real enricher."""

import os
import time
from datetime import UTC, datetime, timedelta

from ingestion.runtime import producer, publish, schema, topic
from ingestion.schemas import ENRICHED, OFFCHAIN, ONCHAIN
from tests.database_access import disposable_database
from tests.verify_phase3 import kafka_records

ACTOR = "0x" + "a" * 40
RECIPIENT = "0x" + "b" * 40
WAIT = 4


def eventually(predicate, message):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if result := predicate():
            return result
        time.sleep(0.1)
    raise AssertionError(message)


def data(config, index, operation, revision=0, replacement=False):
    tx_hash = f"0x{index:064x}"
    stamp = (
        (datetime(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=index))
        .isoformat()
        .replace("+00:00", "Z")
    )
    identity = {"schema_version": 1, "chain_id": config["chain_id"], "tx_hash": tx_hash}
    event = identity | {
        "kind": "event",
        "block_number": index,
        "tx_index": 0,
        "log_index": 1,
        "block_hash": f"0x{index + 100 + int(replacement):064x}",
        "block_timestamp": stamp,
        "contract_address": config["contract_address"],
        "operation": operation,
        "actor": ACTOR,
        "recipient": RECIPIENT if operation == "PAYMENT" else None,
        "amount_raw": str((40 if operation == "LOAN_REPAID" else 100) * 10**18),
        "loan_id": None if operation == "PAYMENT" else 1,
        "remaining_debt_raw": str(60 * 10**18) if operation == "LOAN_REPAID" else None,
        "revision": revision,
    }
    session = identity | {
        "session_id": "integration-session",
        "device_id": "device-01",
        "submitted_at": stamp,
    }
    return event, session


def exercise():
    assert os.environ["STREAM_TOPIC_PREFIX"].startswith(
        "accept-"
    ) and schema().startswith("accept_")
    client = producer()
    with disposable_database() as db:
        config = db.execute("SELECT * FROM stream_config").fetchone()

        def send(name, record):
            key = (
                record["tx_hash"]
                if name == OFFCHAIN
                else record.get("actor", record["contract_address"])
            )
            publish(client, topic(name), f"{config['chain_id']}:{key}", record)

        def event_count(limit):
            return (
                db.execute("SELECT count(*) AS n FROM transactions").fetchone()["n"]
                == limit
            )

        def session_count(limit):
            return (
                db.execute("SELECT count(*) AS n FROM sessions").fetchone()["n"]
                == limit
            )

        def enriched(count, published=True):
            rows = db.execute(
                "SELECT t.block_number, e.context_missing, e.features FROM enriched_transactions e "
                "JOIN transactions t USING(event_id) ORDER BY t.block_number",
            ).fetchall()
            sent = db.execute(
                "SELECT count(sent_at) AS sent FROM outbox WHERE topic=%s",
                (topic(ENRICHED),),
            ).fetchone()["sent"]
            return (
                rows
                if len(rows) == count and (not published or sent >= count)
                else None
            )

        payment, first = data(config, 1, "PAYMENT")
        issuance, second = data(config, 2, "LOAN_ISSUED")
        repayment, third = data(config, 3, "LOAN_REPAID")
        later, fourth = data(config, 4, "PAYMENT")
        send(OFFCHAIN, first)
        eventually(lambda: session_count(1), "off-chain-first session did not persist")
        send(ONCHAIN, payment)
        eventually(lambda: enriched(1), "off-chain-first join failed")
        send(ONCHAIN, issuance)
        eventually(lambda: event_count(2), "on-chain-first event did not persist")
        assert enriched(1, published=False)
        send(OFFCHAIN, second)
        eventually(lambda: enriched(2), "on-chain-first join failed")

        send(ONCHAIN, repayment)
        send(OFFCHAIN, fourth)
        send(ONCHAIN, later)
        eventually(lambda: event_count(4), "pending rows did not persist")
        assert enriched(2, published=False), (
            "later ready event bypassed the earlier pending head"
        )
        rows = eventually(lambda: enriched(4), "missing context did not expire")
        assert [row["context_missing"] for row in rows] == [False, False, True, False]
        assert [row["features"]["active_loans"] for row in rows] == [0, 0, 1, 1]
        assert [row["features"]["tx_count_1min"] for row in rows] == [0, 1, 2, 3]
        assert (
            db.execute("SELECT remaining_debt FROM loans").fetchone()["remaining_debt"]
            == 60 * 10**18
        )

        send(
            OFFCHAIN, third
        )  # A late file is kept without changing the original result.
        send(OFFCHAIN, first)
        send(
            ONCHAIN,
            payment | {"block_timestamp": payment["block_timestamp"][:-1] + ".000Z"},
        )
        send(ONCHAIN, payment | {"expected_label": 1})
        eventually(
            lambda: db.execute("SELECT 1 FROM rejected_messages").fetchone(),
            "invalid Kafka record not rejected",
        )
        assert eventually(lambda: session_count(4), "late context did not persist")
        assert len(kafka_records(ENRICHED)) == 4
        assert enriched(4)[2]["context_missing"]

        rewind = {
            "schema_version": 1,
            "kind": "rewind",
            "chain_id": config["chain_id"],
            "contract_address": config["contract_address"],
            "ancestor": 2,
            "revision": 1,
        }
        send(ONCHAIN, rewind)
        eventually(
            lambda: event_count(2), "rewind did not remove orphaned transactions"
        )
        assert (
            db.execute("SELECT remaining_debt FROM loans").fetchone()["remaining_debt"]
            == 100 * 10**18
        )
        assert (
            db.execute("SELECT count(*) AS n FROM orphaned_transactions").fetchone()[
                "n"
            ]
            == 2
        )
        send(ONCHAIN, rewind)
        send(ONCHAIN, repayment)
        canonical, _ = data(config, 3, "LOAN_REPAID", revision=1, replacement=True)
        send(ONCHAIN, canonical)
        rows = eventually(lambda: enriched(3), "replacement was not processed")
        assert not rows[-1]["context_missing"]

        def replay_done():
            records = kafka_records(ENRICHED)
            return records if len(records) == 7 else None

        records = eventually(replay_done, "expected two retractions and a replacement")
        assert [record["kind"] for record in records] == ["upsert"] * 4 + [
            "retract",
            "retract",
            "upsert",
        ]
        assert records[-1]["block_hash"] == canonical["block_hash"]
        assert (
            db.execute("SELECT count(*) AS n FROM rejected_messages").fetchone()["n"]
            == 1
        )
        assert (
            db.execute("SELECT count(*) AS n FROM enriched_transactions").fetchone()[
                "n"
            ]
            == 3
        )
    print(
        "Passed both arrival orders, head-of-line ordering, missing and late context, duplicate and schema rejection, "
        "orphan retraction, stale-event rejection and deterministic loan rebuild."
    )


if __name__ == "__main__":
    exercise()
