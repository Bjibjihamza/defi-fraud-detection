"""Deterministic identifiers and exact-byte evidence storage."""

import hashlib
import json
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

EVIDENCE_ROOT = Path("data/evidence")


class EvidenceConflict(RuntimeError):
    pass


def digest_hex(data):
    return "0x" + hashlib.sha256(data).hexdigest()


def json_bytes(document):
    return (
        json.dumps(
            document,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")


def alert_identity(event_id, version, revision, block_hash):
    return digest_hex(
        json_bytes(["defi-alert-v1", event_id, version, revision, block_hash])
    )


def event_identity(event_id):
    return digest_hex(event_id.encode("utf-8"))


def evidence_document(row):
    event = row["event_snapshot"]
    return {
        "schema_version": 1,
        "alert_id": row["alert_id"],
        "event_id": row["event_id"],
        "event_revision": row["revision"],
        "block_hash": event["block_hash"],
        "tx_hash": event["tx_hash"],
        "chain_id": event["chain_id"],
        "block_number": event["block_number"],
        "log_index": event["log_index"],
        "operation": event["operation"],
        "amount_raw": event["amount_raw"],
        "risk_score": row["risk_score"],
        "severity": row["severity"],
        "threshold": row["critical_threshold"],
        "model_version": row["model_version"],
        "features": row["features"],
        "detected_at": row["scored_at"]
        .isoformat(timespec="microseconds")
        .replace("+00:00", "Z"),
    }


def save_evidence(root, document):
    alert_id = document["alert_id"]
    if not re.fullmatch(r"0x[0-9a-f]{64}", alert_id):
        raise ValueError("Invalid alert ID")
    path = root / f"{alert_id[2:]}.json"
    content = json_bytes(document)
    # A crash can leave a finished original before its SQL digest. Retries keep those bytes.
    with NamedTemporaryFile(dir=root) as scratch:
        scratch.write(content)
        scratch.flush()
        os.fsync(scratch.fileno())
        try:
            os.link(scratch.name, path)
            fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        except FileExistsError:
            pass
    if path.read_bytes() != content:
        raise EvidenceConflict(f"Different bytes already exist for {alert_id}")
    return path.name, digest_hex(content)
