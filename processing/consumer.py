"""Durable two-stream join, ordered features, and enriched outbox relay."""

import json
import os
from datetime import datetime

from confluent_kafka import Consumer, KafkaException, TopicPartition
from psycopg.types.json import Jsonb
from pydantic import ValidationError

from ingestion.runtime import (
    LOG,
    MAX_RECORD,
    database,
    drain,
    enqueue,
    kafka_config,
    lock_role,
    producer,
    running,
    settings,
    tick,
    topic,
)
from ingestion.schemas import ENRICHED, OFFCHAIN, ONCHAIN, OnchainEvent, Rewind, Session
from processing.feature_engineering import calculate_features

POSITION_FIELDS = ("block_number", "tx_index", "log_index")


class InvalidRecord(ValueError):
    pass


def save_session(db, session):
    params = (
        session.chain_id,
        session.tx_hash,
        session.session_id,
        session.device_id,
        datetime.fromisoformat(session.submitted_at),
    )
    written = db.execute(
        "INSERT INTO sessions (chain_id, tx_hash, session_id, device_id, submitted_at) "
        "VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING 1",
        params,
    ).fetchone()
    if not written:
        old = db.execute(
            "SELECT session_id,device_id,submitted_at FROM sessions WHERE chain_id=%s AND tx_hash=%s",
            params[:2],
        ).fetchone()
        if tuple(old.values()) != params[2:]:
            raise InvalidRecord("conflicting session metadata")


def save_event(db, event, wait_seconds):
    scope = event.chain_id, event.contract_address
    if db.execute(
        "SELECT 1 FROM rewinds WHERE chain_id=%s AND contract_address=%s AND revision>%s AND ancestor<%s",
        (*scope, event.revision, event.block_number),
    ).fetchone():
        return
    revision = db.execute(
        "SELECT coalesce(max(revision),0) AS revision FROM rewinds WHERE chain_id=%s AND contract_address=%s",
        scope,
    ).fetchone()["revision"]
    if event.revision > revision:
        raise InvalidRecord("event revision has no matching rewind")
    existing = db.execute(
        "SELECT * FROM transactions WHERE event_id=%s", (event.event_id,)
    ).fetchone()
    if existing:
        if event != wire_event(existing):
            raise InvalidRecord("conflicting copy of event")
        return

    # The single on-chain partition is ordered globally. Reject an unexpected late insertion.
    if db.execute(
        "SELECT 1 FROM transactions WHERE chain_id=%s AND contract_address=%s "
        "AND (block_number,tx_index,log_index)>=(%s,%s,%s) LIMIT 1",
        (*scope, event.block_number, event.tx_index, event.log_index),
    ).fetchone():
        raise InvalidRecord("out-of-order canonical event")
    for address in {event.actor, event.recipient} - {None}:
        db.execute(
            "INSERT INTO wallets VALUES (%s,%s) ON CONFLICT DO NOTHING",
            (event.chain_id, address),
        )
    db.execute(
        """
        INSERT INTO transactions (
            event_id,chain_id,tx_hash,log_index,block_number,tx_index,block_hash,block_timestamp,
            contract_address,actor,recipient,operation,amount_raw,loan_id,remaining_debt_raw,revision,context_deadline
        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,clock_timestamp()+make_interval(secs=>%s))
        """,
        (
            event.event_id,
            event.chain_id,
            event.tx_hash,
            event.log_index,
            event.block_number,
            event.tx_index,
            event.block_hash,
            datetime.fromisoformat(event.block_timestamp),
            event.contract_address,
            event.actor,
            event.recipient,
            event.operation,
            int(event.amount_raw),
            event.loan_id,
            int(event.remaining_debt_raw)
            if event.remaining_debt_raw is not None
            else None,
            event.revision,
            wait_seconds,
        ),
    )


def apply_loan(db, row):
    scope = row["chain_id"], row["contract_address"], row["loan_id"]
    if row["operation"] == "LOAN_ISSUED":
        db.execute(
            "INSERT INTO loans (chain_id,contract_address,loan_id,borrower,principal,remaining_debt) "
            "VALUES (%s,%s,%s,%s,%s,%s)",
            (*scope, row["actor"], row["amount_raw"], row["amount_raw"]),
        )
    elif row["operation"] == "LOAN_REPAID":
        updated = db.execute(
            "UPDATE loans SET remaining_debt=%s WHERE chain_id=%s AND contract_address=%s AND loan_id=%s "
            "AND borrower=%s AND remaining_debt=%s+%s",
            (
                row["remaining_debt_raw"],
                *scope,
                row["actor"],
                row["amount_raw"],
                row["remaining_debt_raw"],
            ),
        )
        if updated.rowcount != 1:
            raise RuntimeError(
                f"Loan state does not match canonical repayment {row['event_id']}"
            )


def apply_rewind(db, message):
    scope = message.chain_id, message.contract_address
    old = db.execute(
        "SELECT ancestor FROM rewinds WHERE chain_id=%s AND contract_address=%s AND revision=%s",
        (*scope, message.revision),
    ).fetchone()
    if old:
        if old["ancestor"] != message.ancestor:
            raise InvalidRecord("conflicting rewind")
        return
    last = db.execute(
        "SELECT coalesce(max(revision),0) AS revision FROM rewinds WHERE chain_id=%s AND contract_address=%s",
        scope,
    ).fetchone()["revision"]
    if message.revision != last + 1:
        raise InvalidRecord("nonsequential rewind")
    db.execute(
        "INSERT INTO rewinds VALUES (%s,%s,%s,%s)",
        (*scope, message.revision, message.ancestor),
    )
    orphans = db.execute(
        "SELECT t.*, e.event_id IS NOT NULL AS enriched FROM transactions t "
        "LEFT JOIN enriched_transactions e USING (event_id) "
        "WHERE chain_id=%s AND contract_address=%s AND block_number>%s "
        "ORDER BY block_number,tx_index,log_index",
        (*scope, message.ancestor),
    ).fetchall()
    for orphan in orphans:
        event = wire_event(orphan)
        db.execute(
            "INSERT INTO orphaned_transactions (event_id,revision,block_hash) VALUES (%s,%s,%s)",
            (event.event_id, event.revision, event.block_hash),
        )
        if orphan["enriched"]:
            db.execute(
                "DELETE FROM outbox WHERE message_id=%s AND sent_at IS NULL",
                (f"enriched:{event.event_id}:{event.revision}",),
            )
            message_id = f"retract:{event.event_id}:{message.revision}"
            enqueue(
                db,
                message_id,
                ENRICHED,
                event.key,
                {
                    "schema_version": 1,
                    "kind": "retract",
                    "message_id": message_id,
                    "event_id": event.event_id,
                    "block_hash": event.block_hash,
                    "revision": message.revision,
                },
            )
    db.execute(
        "DELETE FROM transactions WHERE chain_id=%s AND contract_address=%s AND block_number>%s",
        (*scope, message.ancestor),
    )
    db.execute("DELETE FROM loans WHERE chain_id=%s AND contract_address=%s", scope)
    for event in db.execute(
        "SELECT t.* FROM transactions t JOIN enriched_transactions e USING (event_id) "
        "WHERE chain_id=%s AND contract_address=%s AND loan_id IS NOT NULL "
        "ORDER BY block_number,tx_index,log_index",
        scope,
    ):
        apply_loan(db, event)
    db.execute(
        "DELETE FROM wallets w WHERE w.chain_id=%s AND NOT EXISTS "
        "(SELECT 1 FROM transactions t WHERE t.chain_id=w.chain_id AND (t.actor=w.address OR t.recipient=w.address))",
        (message.chain_id,),
    )
    LOG.warning(
        "rewind_applied revision=%s ancestor=%s orphan_count=%s",
        message.revision,
        message.ancestor,
        len(orphans),
    )


def wire_event(row):
    return OnchainEvent(
        schema_version=1,
        chain_id=row["chain_id"],
        tx_hash=row["tx_hash"],
        block_number=row["block_number"],
        tx_index=row["tx_index"],
        log_index=row["log_index"],
        block_hash=row["block_hash"],
        block_timestamp=row["block_timestamp"].isoformat().replace("+00:00", "Z"),
        contract_address=row["contract_address"],
        operation=row["operation"],
        actor=row["actor"],
        recipient=row["recipient"],
        amount_raw=str(row["amount_raw"]),
        loan_id=int(row["loan_id"]) if row["loan_id"] is not None else None,
        remaining_debt_raw=str(row["remaining_debt_raw"])
        if row["remaining_debt_raw"] is not None
        else None,
        revision=row["revision"],
    )


def ingest(db, message, config, wait):
    raw = message.value()
    if raw is None or len(raw) > MAX_RECORD:
        raise InvalidRecord("invalid message size")
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError) as error:
        raise InvalidRecord("invalid JSON") from error
    if (
        not isinstance(payload, dict)
        or type(payload.get("schema_version")) is not int
        or payload["schema_version"] != 1
    ):
        raise InvalidRecord("unsupported schema")
    if message.topic() == topic(OFFCHAIN):
        record = Session.model_validate(payload)
    elif payload.get("kind") == "rewind":
        record = Rewind.model_validate(payload)
    else:
        record = OnchainEvent.model_validate(payload)
    if message.key() != record.key.encode() or record.chain_id != config["chain_id"]:
        raise InvalidRecord("invalid key or chain")
    if isinstance(record, Session):
        save_session(db, record)
    elif record.contract_address != config["contract_address"]:
        raise InvalidRecord("event originated from a different deployment")
    elif isinstance(record, Rewind):
        apply_rewind(db, record)
    else:
        save_event(db, record, wait)


def enrich_next(db, decimals):
    candidate = db.execute(
        """
        SELECT t.*, t.context_deadline <= clock_timestamp() AS expired
        FROM transactions t
        WHERE NOT EXISTS (SELECT 1 FROM enriched_transactions e WHERE e.event_id=t.event_id)
        ORDER BY block_number,tx_index,log_index LIMIT 1
        """
    ).fetchone()
    if not candidate:
        return False
    # Retain late session rows for diagnostics but freeze the original feature decision.
    session = db.execute(
        "SELECT session_id,device_id,submitted_at FROM sessions "
        "WHERE chain_id=%s AND tx_hash=%s AND received_at<=%s",
        (candidate["chain_id"], candidate["tx_hash"], candidate["context_deadline"]),
    ).fetchone()
    if session is None and not candidate["expired"]:
        return False
    scope = candidate["chain_id"], candidate["contract_address"], candidate["actor"]
    history = db.execute(
        "SELECT block_number, tx_index, log_index, block_timestamp, amount_raw, operation, recipient "
        "FROM transactions WHERE chain_id=%s AND contract_address=%s AND actor=%s AND block_timestamp<=%s "
        "AND (block_number,tx_index,log_index)<(%s,%s,%s)",
        (
            *scope,
            candidate["block_timestamp"],
            *(candidate[key] for key in POSITION_FIELDS),
        ),
    ).fetchall()
    active_loans = db.execute(
        "SELECT count(*) AS count FROM loans WHERE chain_id=%s AND contract_address=%s AND borrower=%s "
        "AND remaining_debt>0",
        scope,
    ).fetchone()["count"]
    features = calculate_features(candidate, history, active_loans, decimals)
    event = wire_event(candidate)
    payload = event.model_dump()
    message_id = f"enriched:{event.event_id}:{event.revision}"
    payload.update(
        kind="upsert",
        message_id=message_id,
        event_id=event.event_id,
        context_missing=session is None,
        session={
            **session,
            "submitted_at": session["submitted_at"].isoformat().replace("+00:00", "Z"),
        }
        if session
        else None,
        features=features,
    )
    db.execute(
        "INSERT INTO enriched_transactions (event_id,context_missing,features) VALUES (%s,%s,%s)",
        (event.event_id, session is None, Jsonb(features)),
    )
    apply_loan(db, candidate)
    enqueue(db, message_id, ENRICHED, event.key, payload)
    return True


def consume_batch(db, consumer, config, wait):
    messages = consumer.consume(num_messages=64, timeout=0.25)
    if not messages:
        return
    offsets = {}
    with db.transaction():
        for message in messages:
            if message.error():
                raise KafkaException(message.error())
            try:
                with db.transaction():
                    ingest(db, message, config, wait)
            except (InvalidRecord, ValidationError) as error:
                db.execute(
                    "INSERT INTO rejected_messages (source,partition_id,position,reason) VALUES (%s,%s,%s,%s) "
                    "ON CONFLICT DO NOTHING",
                    (
                        message.topic(),
                        message.partition(),
                        message.offset(),
                        type(error).__name__,
                    ),
                )
                LOG.warning(
                    "record_rejected topic=%s offset=%s reason=%s",
                    message.topic(),
                    message.offset(),
                    type(error).__name__,
                )
            offsets[message.topic(), message.partition()] = message.offset() + 1
    committed = consumer.commit(
        offsets=[
            TopicPartition(*position, offset) for position, offset in offsets.items()
        ],
        asynchronous=False,
    )
    for partition in committed:
        if partition.error:
            raise KafkaException(partition.error)


def main():
    settings(worker=True)
    wait_seconds = float(os.environ.get("JOIN_WAIT_SECONDS", "5"))
    if not 0 <= wait_seconds <= 3600:
        raise ValueError("JOIN_WAIT_SECONDS must be 0–3600")
    consumer = Consumer(
        kafka_config()
        | {
            "group.id": topic("phase3-enricher-v1"),
            "enable.auto.commit": False,
            "enable.auto.offset.store": False,
            "auto.offset.reset": "earliest",
            "allow.auto.create.topics": False,
        }
    )
    client = producer()
    try:
        with database() as db:
            lock_role(db, "enricher")
            config = db.execute("SELECT * FROM stream_config").fetchone()
            consumer.subscribe([topic(ONCHAIN), topic(OFFCHAIN)])
            while running():
                tick()
                consume_batch(db, consumer, config, wait_seconds)
                with db.transaction():
                    for _ in range(64):
                        if not enrich_next(db, config["token_decimals"]):
                            break
                drain(db, client, ENRICHED)
    finally:
        consumer.close()


if __name__ == "__main__":
    main()
