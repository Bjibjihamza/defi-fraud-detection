"""Parameterized, snapshot-consistent queries over the pipeline's persisted records."""

from contextlib import contextmanager

from ingestion.runtime import database

PREDICTIONS = """
    SELECT p.*, (t.event_id IS NOT NULL AND p.retracted_at IS NULL) AS canonical
    FROM predictions p JOIN prediction_events e USING (event_id, revision)
    LEFT JOIN transactions t ON (t.event_id,t.revision,t.block_hash) =
                               (e.event_id,e.revision,e.block_hash)
"""
TX_VERSIONS = """
    SELECT event_id, chain_id, tx_hash, log_index, block_number, tx_index, block_hash,
           block_timestamp, contract_address, actor, recipient, operation, amount_raw::text,
           loan_id::text, remaining_debt_raw::text, revision, true AS canonical
    FROM transactions
    UNION ALL
    SELECT e.event_id, (s->>'chain_id')::bigint, s->>'tx_hash', (s->>'log_index')::integer,
           (s->>'block_number')::bigint, (s->>'tx_index')::integer, e.block_hash,
           (s->>'block_timestamp')::timestamptz, s->>'contract_address', s->>'actor',
           s->>'recipient', s->>'operation', s->>'amount_raw', s->>'loan_id',
           s->>'remaining_debt_raw', e.revision, false
    FROM prediction_events e CROSS JOIN LATERAL (SELECT e.event_snapshot) snapshot(s)
    WHERE NOT EXISTS (
        SELECT 1 FROM transactions t WHERE (t.event_id,t.revision,t.block_hash) =
                                           (e.event_id,e.revision,e.block_hash)
    )
"""
TRANSACTIONS = f"""
    SELECT v.*, latest.severity
    FROM ({TX_VERSIONS}) v
    LEFT JOIN LATERAL (
        SELECT p.severity FROM predictions p WHERE (p.event_id,p.revision)=(v.event_id,v.revision)
        ORDER BY p.scored_at DESC, p.model_version DESC LIMIT 1
    ) latest ON true
"""
ALERTS = f"""
    SELECT a.*, p.canonical AND a.retracted_at IS NULL AS canonical,
           p.risk_score, p.elevated_threshold, p.critical_threshold,
           e.event_snapshot->>'operation' AS operation,
           e.event_snapshot->>'amount_raw' AS amount_raw, ap.status AS proof_status
    FROM alerts a JOIN ({PREDICTIONS}) p USING (event_id,revision,model_version)
    JOIN prediction_events e USING (event_id,revision)
    LEFT JOIN audit_proofs ap USING (alert_id)
"""
PROOFS = f"""
    SELECT ap.alert_id,a.event_id,a.revision,a.canonical,
           (e.event_snapshot->>'chain_id')::bigint AS chain_id,
           e.event_snapshot->>'tx_hash' AS original_tx_hash,
           (e.event_snapshot->>'block_number')::bigint AS original_block,
           (e.event_snapshot->>'log_index')::integer AS original_log_index,
           ap.status,ap.digest,ap.anchor_tx_hash,ap.anchor_block,ap.anchor_block_hash,
           ap.issuer,ap.gas_used,ap.effective_gas_price::text,
           (ap.effective_gas_price * ap.gas_used)::text AS gas_cost_wei,
           ap.requested_at,ap.submitted_at,ap.receipt_observed_at,ap.confirmed_at,
           ap.anchor_orphaned_at,ap.attempt_count,ap.retryable
    FROM audit_proofs ap JOIN ({ALERTS}) a USING (alert_id)
    JOIN prediction_events e USING (event_id,revision)
"""


@contextmanager
def snapshot():
    with database() as db, db.transaction():
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        db.execute("SET LOCAL statement_timeout = '3s'")
        # Compiling these small queries takes far longer than running them.
        db.execute("SET LOCAL jit = off")
        yield db


def network(db):
    row = db.execute(
        "SELECT chain_id,contract_address,token_decimals FROM stream_config"
    ).fetchone()
    if row is None:
        raise RuntimeError("Stream configuration is missing")
    return row


def page(db, source, clauses, params, ordering, limit, offset):
    # SQL fragments are internal constants. Values always travel as bound parameters.
    where = " AND ".join(clauses) or "true"
    filtered = f"FROM ({source}) resource WHERE {where}"
    return {
        "items": db.execute(
            f"SELECT * {filtered} ORDER BY {ordering} LIMIT %s OFFSET %s",
            (*params, limit, offset),
        ).fetchall(),
        "total": db.execute(f"SELECT count(*) AS n {filtered}", params).fetchone()["n"],
        "limit": limit,
        "offset": offset,
    }


def transaction(db, event_id, revision=None):
    return db.execute(
        f"""
        SELECT * FROM ({TRANSACTIONS}) tx WHERE event_id=%s
        AND (%s::bigint IS NULL OR revision=%s)
        ORDER BY canonical DESC,revision DESC LIMIT 1
        """,
        (event_id, revision, revision),
    ).fetchone()


def proof(db, alert_id):
    return db.execute(
        f"SELECT * FROM ({PROOFS}) proof WHERE alert_id=%s", (alert_id,)
    ).fetchone()


def metrics(db):
    operations = db.execute(
        "SELECT operation,count(*) AS n FROM transactions GROUP BY operation"
    ).fetchall()
    severities = db.execute(
        f"SELECT severity,count(*) AS n FROM ({PREDICTIONS}) p WHERE canonical GROUP BY severity"
    ).fetchall()
    counts = db.execute(
        f"""
        SELECT
          (SELECT count(*) FROM transactions) AS transactions,
          (SELECT count(*) FROM orphaned_transactions) AS transaction_history,
          (SELECT count(*) FROM ({PREDICTIONS}) p WHERE canonical) AS predictions,
          (SELECT count(*) FROM ({PREDICTIONS}) p WHERE NOT canonical) AS prediction_history,
          (SELECT count(*) FROM ({ALERTS}) a WHERE canonical) AS alerts,
          (SELECT count(*) FROM ({ALERTS}) a WHERE NOT canonical) AS alert_history,
          (SELECT count(*) FROM ({PROOFS}) ap WHERE status='CONFIRMED'
              AND canonical AND anchor_orphaned_at IS NULL) AS confirmed_proofs,
          (SELECT count(*) FROM ({PROOFS}) ap WHERE confirmed_at IS NOT NULL
              AND (NOT canonical OR anchor_orphaned_at IS NOT NULL)) AS historical_confirmed_proofs,
          (SELECT count(*) FROM outbox WHERE sent_at IS NULL) AS outbox_pending,
          (SELECT count(*) FROM rejected_messages) AS rejected_messages,
          (SELECT count(*) FROM ({PROOFS}) ap WHERE canonical
              AND status <> 'CONFIRMED' AND retryable) AS audit_retries_pending
        """
    ).fetchone()
    return counts | {
        "network": network(db),
        "operations": {r["operation"]: r["n"] for r in operations},
        "severities": {r["severity"]: r["n"] for r in severities},
        "activity": db.execute(
            """
            SELECT date_trunc('hour',block_timestamp) AS hour,operation,count(*) AS count
            FROM transactions WHERE block_timestamp >=
                (SELECT date_trunc('hour',max(block_timestamp)) - interval '47 hours' FROM transactions)
            GROUP BY 1,2 ORDER BY 1,2
            """
        ).fetchall(),
        "checkpoint": db.execute(
            """
            SELECT scanned_block,published_block,revision FROM checkpoints
            JOIN stream_config USING (chain_id,contract_address)
            """
        ).fetchone(),
    }


def simulation(db, run_id):
    row = db.execute(
        "SELECT * FROM simulation_runs WHERE run_id=%s AND lab_request IS NULL", (run_id,)
    ).fetchone()
    if row is None:
        return None
    results = db.execute(
        f"""
        SELECT st.tx_hash,t.event_id,t.operation,p.severity,a.alert_id
        FROM simulation_transactions st CROSS JOIN stream_config config
        LEFT JOIN transactions t ON t.chain_id=config.chain_id AND t.tx_hash=st.tx_hash
        LEFT JOIN LATERAL (
            SELECT model_version,severity FROM ({PREDICTIONS}) p
            WHERE p.canonical AND (p.event_id,p.revision)=(t.event_id,t.revision)
            ORDER BY p.scored_at DESC, p.model_version DESC LIMIT 1
        ) p ON true
        LEFT JOIN alerts a ON (a.event_id,a.revision,a.model_version)=(t.event_id,t.revision,p.model_version)
          AND a.retracted_at IS NULL
        WHERE st.run_id=%s ORDER BY st.position,t.log_index
        """,
        (run_id,),
    ).fetchall()
    return row | {
        "results": results,
        "completed_transactions": len({r["tx_hash"] for r in results}),
    }
