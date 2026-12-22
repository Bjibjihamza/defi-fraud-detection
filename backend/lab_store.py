"""Durable Lab queue and provenance for the transaction lifecycle."""

from psycopg.types.json import Jsonb

from backend import simulations
from backend.lab_schemas import Campaign
from ingestion.runtime import schema

RUNS = """
    SELECT run_id,lab_request AS request,status,planned_transactions,created_at,started_at,finished_at,error
    FROM simulation_runs WHERE lab_request IS NOT NULL
"""
STEPS = """
    SELECT l.*, l.amount_raw::text AS amount_raw, coalesce(t.loan_id,l.loan_id)::text AS loan_id,
           coalesce(t.event_id,old.event_id) AS event_id, t.revision,
           coalesce(t.block_timestamp,(o.payload->>'block_timestamp')::timestamptz) AS block_timestamp,
           CASE WHEN t.event_id IS NOT NULL THEN true WHEN old.event_id IS NOT NULL THEN false END AS canonical,
           o.created_at AS collected_at, t.received_at AS ingested_at,
           s.received_at AS session_at, e.context_missing, e.enriched_at,
           p.model_version,p.risk_score,p.severity,p.elevated_threshold,p.critical_threshold,p.scored_at,
           a.alert_id,a.severity AS alert_severity,a.raised_at,
           ap.status AS proof_status,ap.anchor_tx_hash,ap.anchor_block,
           ap.submitted_at AS proof_submitted_at,ap.confirmed_at,
           ap.anchor_orphaned_at,ap.retryable
    FROM lab_steps l CROSS JOIN stream_config config
    LEFT JOIN LATERAL (
        SELECT payload,created_at FROM outbox
        WHERE payload->>'kind'='event' AND payload->>'tx_hash'=l.tx_hash
          AND payload->>'block_hash'=l.block_hash AND payload->>'chain_id'=config.chain_id::text
          AND payload->>'contract_address'=config.contract_address
        ORDER BY seq DESC LIMIT 1
    ) o ON true
    LEFT JOIN transactions t ON t.chain_id=config.chain_id AND t.tx_hash=l.tx_hash
      AND t.block_hash=l.block_hash AND t.contract_address=config.contract_address
    LEFT JOIN LATERAL (
        SELECT event_id FROM orphaned_transactions
        WHERE event_id = concat(config.chain_id,':',l.tx_hash,':',o.payload->>'log_index')
          AND block_hash=l.block_hash LIMIT 1
    ) old ON true
    LEFT JOIN sessions s ON (s.chain_id,s.tx_hash)=(t.chain_id,t.tx_hash)
    LEFT JOIN enriched_transactions e ON e.event_id=t.event_id
    LEFT JOIN LATERAL (
        SELECT p.* FROM predictions p JOIN prediction_events e USING(event_id,revision)
        WHERE (p.event_id,p.revision,e.block_hash)=(t.event_id,t.revision,t.block_hash)
          AND p.retracted_at IS NULL ORDER BY p.scored_at DESC,p.model_version LIMIT 1
    ) p ON true
    LEFT JOIN alerts a ON (a.event_id,a.revision,a.model_version)=(p.event_id,p.revision,p.model_version)
      AND a.retracted_at IS NULL
    LEFT JOIN audit_proofs ap ON ap.alert_id=a.alert_id
    WHERE l.run_id=%s ORDER BY l.position
"""


class RateLimited(Exception):
    pass


class KeyMismatch(Exception):
    pass


def enqueue(db, key, payload):
    body = payload.model_dump(mode="json")
    campaign = isinstance(payload, Campaign)
    with db.transaction():
        db.execute(
            "SELECT pg_advisory_xact_lock(hashtext(%s))", (f"{schema()}:lab-enqueue",)
        )
        previous = db.execute(
            "SELECT lab_request FROM simulation_runs WHERE run_id=%s", (key,)
        ).fetchone()
        if previous:
            if previous["lab_request"] != body:
                raise KeyMismatch
            return
        health = db.execute(simulations.RUNNER_STATUS).fetchone()
        if not health or not health["healthy"]:
            raise simulations.RunnerUnavailable
        if db.execute(
            "SELECT 1 FROM simulation_runs WHERE status IN ('QUEUED','RUNNING')"
        ).fetchone():
            raise simulations.Busy
        if db.execute(
            RUNS + " AND created_at > clock_timestamp() - interval '2 seconds'"
        ).fetchone():
            raise RateLimited
        scenario = (
            ("MIXED" if len(payload.scenarios) > 1 else payload.scenarios[0])
            if campaign
            else "MANUAL"
        )
        row = db.execute(
            """
            INSERT INTO simulation_runs (run_id,scenario,seed,count,planned_transactions,status,lab_request)
            VALUES (%s,%s,%s,%s,%s,'QUEUED',%s) ON CONFLICT DO NOTHING RETURNING run_id
        """,
            (
                key,
                scenario,
                payload.seed if campaign else 0,
                payload.count if campaign else 1,
                payload.planned if campaign else 1,
                Jsonb(body),
            ),
        ).fetchone()
        if row is None:
            raise simulations.Busy


def stage(at=None, otherwise="PENDING"):
    return {"at": at, "state": "COMPLETE" if at else otherwise}


def step(row):
    submitted = row["submitted_at"]
    receipt = row["receipt_at"]
    failed = row["state"] == "FAILED"
    orphaned = row["canonical"] is False
    context_missing = row["context_missing"]
    done = row["enriched_at"]
    severity = row["severity"]
    proof_status = row["proof_status"]
    after = "NOT_APPLICABLE" if failed else "INCOMPLETE" if orphaned else "PENDING"
    stages = {
        "submitted": stage(
            submitted,
            "FAILED"
            if failed
            else "INCOMPLETE"
            if row["state"] == "INCOMPLETE"
            else "PENDING",
        ),
        "mined": {"at": receipt, "state": "FAILED"}
        if failed and receipt
        else stage(receipt, "INCOMPLETE" if row["state"] == "INCOMPLETE" else after),
        "collected": stage(row["collected_at"], after),
        "correlated": (
            {"at": done, "state": "INCOMPLETE"}
            if context_missing
            else stage(
                max(row["session_at"], row["ingested_at"])
                if done and row["session_at"]
                else None,
                after,
            )
        ),
        "features": stage(done, after),
        "prediction": stage(row["scored_at"], after),
        "alert": stage(
            row["raised_at"], "NOT_APPLICABLE" if severity == "NORMAL" else after
        ),
        "proof": (
            {"at": row["anchor_orphaned_at"], "state": "INCOMPLETE"}
            if row["anchor_orphaned_at"]
            else stage(
                row["confirmed_at"],
                "FAILED"
                if proof_status == "FAILED" and not row["retryable"]
                else "NOT_APPLICABLE"
                if severity and severity != "CRITICAL"
                else after,
            )
        ),
    }
    return row | {
        "stages": stages,
        "prediction": {
            key: row[key]
            for key in (
                "model_version",
                "risk_score",
                "severity",
                "elevated_threshold",
                "critical_threshold",
            )
        }
        if severity
        else None,
        "alert": {"alert_id": row["alert_id"], "severity": row["alert_severity"]}
        if row["alert_id"]
        else None,
        "proof": {key: row[key] for key in ("anchor_tx_hash", "anchor_block")}
        | {
            "status": proof_status,
            "submitted_at": row["proof_submitted_at"],
            "confirmed_at": row["confirmed_at"],
        }
        if proof_status
        else None,
    }


def get_run(db, run_id):
    row = db.execute(RUNS + " AND run_id=%s", (run_id,)).fetchone()
    if row is None:
        return None
    steps = [step(record) for record in db.execute(STEPS, (run_id,)).fetchall()]
    return row | {
        "steps": steps,
        "successful": sum(x["state"] == "MINED" for x in steps),
        "failed": sum(x["state"] == "FAILED" for x in steps),
        "incomplete": sum(x["state"] == "INCOMPLETE" for x in steps),
        "skipped": row["planned_transactions"] - len(steps)
        if row["status"] == "FAILED"
        else 0,
    }
