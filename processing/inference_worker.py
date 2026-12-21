"""Score canonical enriched events using the approved, frozen Phase 4 artifact."""

import hashlib
import json
import re
from pathlib import Path
from time import perf_counter

from psycopg.types.json import Jsonb

from audit.proof_generator import alert_identity
from ingestion.runtime import (
    database,
    drain,
    enqueue,
    lock_role,
    producer,
    running,
    settings,
    tick,
)
from ingestion.schemas import ENRICHED, OPERATION_TYPES, OnchainEvent, Session
from machine_learning.model import FeatureVector
from machine_learning.predict import load_artifact, predict
from processing.consumer import wire_event
from processing.worker_io import InvalidMessage, consume, subscription

CRITICAL = "alerts.critical"
MODEL_VERSION = "random_forest-v2-2d1e66f40d4c"
MODEL_DIGEST = "9e5d68c1c375c2cb2af2f763937d4e6df53acf4601a4d4610d4d4474ac4d4520"
ENRICHED_FIELDS = set(OnchainEvent.model_fields) | {
    "context_missing",
    "session",
    "features",
    "event_id",
    "message_id",
}
RETRACT_FIELDS = {
    "schema_version",
    "kind",
    "revision",
    "event_id",
    "block_hash",
    "message_id",
}


def approved_model(root=Path("/workspace/model")):
    path = root / "model.joblib"
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != MODEL_DIGEST:
            raise ValueError("Approved Phase 4 model checksum mismatch")
    artifact = load_artifact(path)
    metadata = artifact["metadata"]
    disk = json.loads((root / "metadata.json").read_text())
    if metadata != disk or metadata["model_version"] != MODEL_VERSION:
        raise ValueError("Approved Phase 4 model metadata mismatch")
    return artifact


def enriched_event(payload, key):
    if set(payload) != ENRICHED_FIELDS:
        raise InvalidMessage("invalid enriched fields")
    event = OnchainEvent.model_validate(
        {field: payload[field] for field in OnchainEvent.model_fields}
        | {"kind": "event"}
    )
    if (
        key != event.key.encode()
        or payload["event_id"] != event.event_id
        or payload["message_id"] != f"enriched:{event.event_id}:{event.revision}"
    ):
        raise InvalidMessage("invalid enriched identity")
    if type(payload["context_missing"]) is not bool or payload["context_missing"] != (
        payload["session"] is None
    ):
        raise InvalidMessage("inconsistent context")
    if payload["session"] is not None:
        if not isinstance(payload["session"], dict) or set(payload["session"]) != {
            "session_id",
            "device_id",
            "submitted_at",
        }:
            raise InvalidMessage("invalid context fields")
        Session.model_validate(
            payload["session"]
            | {
                "schema_version": 1,
                "chain_id": event.chain_id,
                "tx_hash": event.tx_hash,
            }
        )
    vector = FeatureVector.model_validate(payload["features"])
    if vector.operation_type != OPERATION_TYPES[event.operation]:
        raise InvalidMessage("operation feature differs from event operation")
    return event


def retract(db, key, payload):
    if set(payload) != RETRACT_FIELDS:
        raise InvalidMessage("invalid retraction fields")
    event_id, revision, block_hash = (
        payload[field] for field in ("event_id", "revision", "block_hash")
    )
    if (
        not isinstance(event_id, str)
        or not re.fullmatch(r"[1-9]\d{0,18}:0x[0-9a-f]{64}:(0|[1-9]\d{0,9})", event_id)
        or not isinstance(block_hash, str)
        or not re.fullmatch(r"0x[0-9a-f]{64}", block_hash)
        or type(revision) is not int
        or not 0 < revision < 2**63
        or payload["message_id"] != f"retract:{event_id}:{revision}"
        or not re.fullmatch(
            event_id.split(":")[0].encode() + rb":0x[0-9a-f]{40}", key or b""
        )
    ):
        raise InvalidMessage("invalid retraction identity")
    db.execute(
        """
        INSERT INTO prediction_retractions (event_id,revision,block_hash) VALUES (%s,%s,%s)
        ON CONFLICT DO NOTHING
    """,
        (event_id, revision, block_hash),
    )
    db.execute(
        """
        UPDATE predictions p SET retracted_at=clock_timestamp()
        FROM prediction_events e WHERE (p.event_id,p.revision)=(e.event_id,e.revision)
        AND p.event_id=%s AND p.revision<%s AND e.block_hash=%s AND p.retracted_at IS NULL
    """,
        (event_id, revision, block_hash),
    )
    db.execute(
        """
        UPDATE alerts a SET retracted_at=p.retracted_at
        FROM predictions p WHERE (a.event_id,a.revision,a.model_version)=(p.event_id,p.revision,p.model_version)
        AND a.event_id=%s AND p.retracted_at IS NOT NULL AND a.retracted_at IS NULL
    """,
        (event_id,),
    )


def handle(db, key, payload, artifact):
    if payload.get("kind") == "retract":
        retract(db, key, payload)
        return
    if payload.get("kind") != "upsert":
        raise InvalidMessage("unexpected enriched message kind")
    event = enriched_event(payload, key)
    version = artifact["metadata"]["model_version"]
    identity = (event.event_id, event.revision, version)
    if db.execute(
        "SELECT 1 FROM predictions WHERE (event_id,revision,model_version)=(%s,%s,%s)",
        identity,
    ).fetchone():
        return
    # The upstream outbox and enriched row commit together. An already-replaced row is stale.
    canonical = db.execute(
        """
        SELECT t.*,e.features AS canonical_features,e.enriched_at,e.context_missing
        FROM transactions t JOIN enriched_transactions e USING (event_id)
        WHERE t.event_id=%s AND t.revision=%s AND t.block_hash=%s FOR KEY SHARE OF t
    """,
        (event.event_id, event.revision, event.block_hash),
    ).fetchone()
    if canonical is None:
        return
    if (
        wire_event(canonical) != event
        or canonical["canonical_features"] != payload["features"]
        or canonical["context_missing"] != payload["context_missing"]
    ):
        raise InvalidMessage("envelope disagrees with canonical enrichment")
    start = perf_counter()
    prediction = predict(artifact, payload)
    elapsed = (perf_counter() - start) * 1000
    thresholds = artifact["metadata"]["thresholds"]
    severity = prediction["severity"]
    db.execute(
        """
        INSERT INTO prediction_events VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING
    """,
        (event.event_id, event.revision, event.block_hash, Jsonb(event.model_dump())),
    )
    db.execute(
        """
        INSERT INTO predictions (event_id,revision,model_version,features,risk_score,severity,
            elevated_threshold,critical_threshold,upstream_enriched_at,scoring_ms)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
    """,
        (
            *identity,
            Jsonb(payload["features"]),
            prediction["risk_score"],
            severity,
            thresholds["elevated"],
            thresholds["critical"],
            canonical["enriched_at"],
            elapsed,
        ),
    )
    if severity == "NORMAL":
        return
    alert_id = alert_identity(event.event_id, version, event.revision, event.block_hash)
    db.execute(
        "INSERT INTO alerts (alert_id,event_id,revision,model_version,severity) VALUES (%s,%s,%s,%s,%s)",
        (alert_id, *identity, severity),
    )
    if severity == "CRITICAL":
        enqueue(
            db,
            f"critical:{alert_id}",
            CRITICAL,
            alert_id,
            {
                "schema_version": 1,
                "kind": "critical",
                "alert_id": alert_id,
                "event_id": event.event_id,
                "revision": event.revision,
                "model_version": version,
            },
        )


def main():
    settings(worker=True)
    artifact = approved_model()
    consumer = subscription("phase5-inference-v1", ENRICHED)
    client = producer()
    try:
        with database() as db:
            lock_role(db, "inference")
            while running():
                tick()
                consume(
                    db,
                    consumer,
                    lambda db, key, record: handle(db, key, record, artifact),
                )
                drain(db, client, CRITICAL)
    finally:
        consumer.close()


if __name__ == "__main__":
    main()
