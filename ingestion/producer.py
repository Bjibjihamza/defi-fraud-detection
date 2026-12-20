"""Watch active simulator runs and durably publish complete session JSONL lines."""

import json
from pathlib import Path

from pydantic import ValidationError

from ingestion.runtime import (
    LOG,
    MAX_RECORD,
    database,
    drain,
    enqueue,
    lock_role,
    pause,
    producer,
    running,
    settings,
    tick,
    topic,
)
from ingestion.schemas import OFFCHAIN, Session

ROOT = Path("data/simulations")


def collect_sessions(db, path, expected_chain):
    name = str(path.relative_to(ROOT))
    saved = db.execute(
        "SELECT byte_offset FROM session_files WHERE path=%s", (name,)
    ).fetchone()
    offset = saved["byte_offset"] if saved else 0
    with path.open("rb") as stream:
        if path.stat().st_size < offset:
            raise RuntimeError(f"Simulation session file was truncated: {name}")
        stream.seek(offset)
        entries = []
        for _ in range(128):
            line = stream.readline()
            if not line.endswith(b"\n"):
                break
            end = stream.tell()
            entries.append((offset, line))
            offset = end
    if not entries:
        return False
    with db.transaction():
        for position, line in entries:
            try:
                if len(line) > MAX_RECORD:
                    raise ValueError("session line too large")
                session = Session.model_validate_json(line)
                if session.chain_id != expected_chain:
                    raise ValueError(
                        "session chain does not match configured deployment"
                    )
                message_id = f"session:{session.key}"
                payload = session.model_dump()
                existing = db.execute(
                    "SELECT payload FROM outbox WHERE message_id=%s AND topic=%s",
                    (message_id, topic(OFFCHAIN)),
                ).fetchone()
                if existing and existing["payload"] != payload:
                    raise ValueError("conflicting session metadata")
                enqueue(db, message_id, OFFCHAIN, session.key, payload)
            except (ValidationError, ValueError) as error:
                LOG.warning(
                    "session_rejected file=%s byte=%s reason=%s",
                    name,
                    position,
                    type(error).__name__,
                )
                db.execute(
                    "INSERT INTO rejected_messages (source,partition_id,position,reason) VALUES (%s,0,%s,%s) "
                    "ON CONFLICT DO NOTHING",
                    (name, position, type(error).__name__),
                )
        db.execute(
            "INSERT INTO session_files VALUES (%s,%s) ON CONFLICT (path) DO UPDATE SET byte_offset=excluded.byte_offset",
            (name, offset),
        )
    return True


def main():
    deployment = settings(worker=True)
    client = producer()
    with database() as db:
        lock_role(db, "session-producer")
        expected_chain = db.execute("SELECT chain_id FROM stream_config").fetchone()[
            "chain_id"
        ]
        while running():
            tick()
            progress = drain(db, client, OFFCHAIN) > 0
            # Only the immediate campaign directories are active. Historical archives are excluded.
            for path in sorted(ROOT.glob("*/sessions.jsonl")):
                manifest = path.with_name("campaign.json")
                if (
                    manifest.is_file()
                    and json.loads(manifest.read_text()).get("deployment_id")
                    == deployment
                ):
                    progress = collect_sessions(db, path, expected_chain) or progress
            if not progress:
                pause()


if __name__ == "__main__":
    main()
