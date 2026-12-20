"""Database, Kafka and process primitives shared by the streaming services."""

import logging
import os
import re
import signal
import sys
import time
from pathlib import Path

import psycopg
from confluent_kafka import KafkaError, KafkaException, Producer
from confluent_kafka.admin import AdminClient, NewTopic
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from ingestion.schemas import TOPICS
from simulator.local_chain import connect, identifier, load_deployment

LOG = logging.getLogger("stream")
HEARTBEAT = Path("/tmp/phase3-heartbeat")
MAX_RECORD = 16_384
_stopping = False


def request_stop(*_):
    global _stopping
    _stopping = True


def running():
    return not _stopping


def settings(*, worker=False):
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s"
    )
    if worker:
        signal.signal(signal.SIGTERM, request_stop)
        signal.signal(signal.SIGINT, request_stop)
    return os.environ.get("STREAM_DEPLOYMENT", "phase2-reference")


def schema():
    value = os.environ.get("STREAM_SCHEMA", "defi_stream")
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", value):
        raise ValueError("Invalid STREAM_SCHEMA")
    return value


def topic(name):
    value = os.environ.get("STREAM_TOPIC_PREFIX", "")
    if value and not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}\.", value):
        raise ValueError(
            "STREAM_TOPIC_PREFIX must be empty or an identifier ending in a dot"
        )
    return value + name


def kafka_config():
    return {
        "bootstrap.servers": os.environ.get("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092")
    }


def database():
    connection = psycopg.connect(
        autocommit=True, row_factory=dict_row, connect_timeout=5
    )
    connection.execute("SET TIME ZONE 'UTC'")
    connection.execute(
        sql.SQL("SET search_path TO {}").format(sql.Identifier(schema()))
    )
    return connection


def lock_role(connection, role):
    lock = connection.execute(
        "SELECT pg_try_advisory_lock(hashtext(%s)) AS held", (f"{schema()}:{role}",)
    )
    if not lock.fetchone()["held"]:
        raise RuntimeError(f"Another {role} instance already owns this stream schema")


def tick():
    HEARTBEAT.touch()


def pause():
    interval = float(os.environ.get("STREAM_POLL_SECONDS", "0.25"))
    if not 0.01 <= interval <= 5:
        raise ValueError("STREAM_POLL_SECONDS must be 0.01–5")
    time.sleep(interval)


def producer():
    return Producer(
        kafka_config()
        | {
            "acks": "all",
            "enable.idempotence": True,
            "linger.ms": 0,
            "delivery.timeout.ms": 5000,
        }
    )


def publish(client, name, key, payload):
    import json

    delivered = []
    client.produce(
        name,
        key=key,
        value=json.dumps(payload, separators=(",", ":"), allow_nan=False),
        on_delivery=lambda error, _: delivered.append(error),
    )
    if client.flush(6) or not delivered:
        raise TimeoutError(f"Kafka delivery timed out for {name}")
    if delivered[0] is not None:
        raise KafkaException(delivered[0])


def enqueue(connection, message_id, name, key, payload):
    connection.execute(
        "INSERT INTO outbox (message_id, topic, message_key, payload) VALUES (%s,%s,%s,%s) "
        "ON CONFLICT (message_id) DO NOTHING",
        (message_id, topic(name), key, Jsonb(payload)),
    )


def drain(connection, client, name, limit=64):
    rows = connection.execute(
        "SELECT seq, message_key, payload FROM outbox WHERE topic=%s AND sent_at IS NULL ORDER BY seq LIMIT %s",
        (topic(name), limit),
    ).fetchall()
    for row in rows:
        if not running():
            return 0
        publish(client, topic(name), row["message_key"], row["payload"])
        # An interrupted acknowledgement can replay the same stable message_id and key.
        connection.execute(
            "UPDATE outbox SET sent_at=clock_timestamp() WHERE seq=%s", (row["seq"],)
        )
        tick()
    return len(rows)


def initialize():
    deployment_id = identifier(settings())
    web3 = connect()
    manifest, contracts = load_deployment(web3, deployment_id)
    binding = (
        manifest["chain_id"],
        contracts["DeFiPlatform"].address.lower(),
        manifest["deployment_block_hash"],
        contracts["DemoToken"].functions.decimals().call(),
    )
    with database() as db, db.transaction():
        db.execute(
            "SELECT pg_advisory_xact_lock(hashtext(%s))", (f"{schema()}:migration",)
        )
        db.execute(
            sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(schema()))
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations (version text PRIMARY KEY)"
        )
        for migration in sorted(Path("database/migrations").glob("*.sql")):
            if not db.execute(
                "SELECT 1 FROM schema_migrations WHERE version=%s", (migration.name,)
            ).fetchone():
                db.execute(migration.read_text(), prepare=False)
                db.execute(
                    "INSERT INTO schema_migrations VALUES (%s)", (migration.name,)
                )
        db.execute(
            "INSERT INTO stream_config VALUES (true,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            binding,
        )
        row = db.execute(
            "SELECT chain_id, contract_address, deployment_hash, token_decimals FROM stream_config"
        ).fetchone()
        if tuple(row.values()) != binding:
            raise RuntimeError(
                "This stream schema is bound to another deployment. Use a separate schema and topic prefix."
            )
    admin = AdminClient(kafka_config())
    for name, future in admin.create_topics(
        [
            NewTopic(
                topic(name),
                1,
                1,
                config={"cleanup.policy": "delete", "retention.ms": "-1"},
            )
            for name in TOPICS
        ],
        operation_timeout=10,
    ).items():
        try:
            future.result(timeout=15)
        except KafkaException as exc:
            if exc.args[0].code() != KafkaError.TOPIC_ALREADY_EXISTS:
                raise
    metadata = admin.list_topics(timeout=10)
    for name in TOPICS:
        existing = metadata.topics.get(topic(name))
        if existing is None or existing.error or len(existing.partitions) != 1:
            raise RuntimeError(f"{topic(name)} needs exactly one partition")
    LOG.info("phase3_ready deployment=%s schema=%s", deployment_id, schema())


if __name__ == "__main__":
    if sys.argv[1:] != ["init"]:
        sys.exit("Use init")
    initialize()
