-- The live Phase 3 rows can be deleted on reorg. These snapshots retain every scored version.
CREATE TABLE prediction_events (
    event_id text NOT NULL,
    revision bigint NOT NULL,
    block_hash text NOT NULL,
    event_snapshot jsonb NOT NULL,
    PRIMARY KEY (event_id, revision)
);
CREATE TABLE prediction_retractions (
    event_id text NOT NULL,
    revision bigint NOT NULL,
    block_hash text NOT NULL,
    retracted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (event_id, revision)
);
CREATE TABLE predictions (
    event_id text NOT NULL,
    revision bigint NOT NULL,
    model_version text NOT NULL,
    features jsonb NOT NULL,
    risk_score double precision NOT NULL CHECK (risk_score BETWEEN 0 AND 100),
    severity text NOT NULL CHECK (severity IN ('NORMAL', 'ELEVATED', 'CRITICAL')),
    elevated_threshold double precision NOT NULL CHECK (elevated_threshold BETWEEN 0 AND 100),
    critical_threshold double precision NOT NULL CHECK (critical_threshold BETWEEN elevated_threshold AND 100),
    scored_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    upstream_enriched_at timestamptz NOT NULL,
    scoring_ms double precision NOT NULL CHECK (scoring_ms >= 0),
    retracted_at timestamptz,
    PRIMARY KEY (event_id, revision, model_version),
    FOREIGN KEY (event_id, revision) REFERENCES prediction_events
);
CREATE UNIQUE INDEX current_prediction ON predictions (event_id, model_version) WHERE retracted_at IS NULL;
CREATE INDEX prediction_scorings ON predictions (scored_at);
CREATE TABLE alerts (
    alert_id text PRIMARY KEY CHECK (alert_id ~ '^0x[0-9a-f]{64}$'),
    event_id text NOT NULL,
    revision bigint NOT NULL,
    model_version text NOT NULL,
    severity text NOT NULL CHECK (severity IN ('ELEVATED', 'CRITICAL')),
    raised_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    retracted_at timestamptz,
    UNIQUE (event_id, revision, model_version),
    FOREIGN KEY (event_id, revision, model_version) REFERENCES predictions
);
CREATE INDEX active_alerts ON alerts (severity, raised_at) WHERE retracted_at IS NULL;
CREATE TABLE audit_proofs (
    alert_id text PRIMARY KEY REFERENCES alerts,
    status text NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','SUBMITTED','CONFIRMED','FAILED')),
    digest text CHECK (digest ~ '^0x[0-9a-f]{64}$'),
    evidence_file text,
    evidence_at timestamptz,
    requested_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    next_attempt_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    retryable boolean NOT NULL DEFAULT true,
    last_error text,
    attempt_count integer NOT NULL DEFAULT 0,
    nonce bigint,
    anchor_tx_hash text UNIQUE,
    submitted_at timestamptz,
    receipt_observed_at timestamptz,
    confirmed_at timestamptz,
    anchor_block bigint,
    anchor_block_hash text,
    issuer text,
    gas_used bigint,
    effective_gas_price numeric(78,0),
    anchor_orphaned_at timestamptz
);
CREATE INDEX pending_proofs ON audit_proofs (next_attempt_at, requested_at)
    WHERE status <> 'CONFIRMED' AND retryable;
CREATE TABLE audit_attempts (
    tx_hash text PRIMARY KEY,
    alert_id text NOT NULL REFERENCES audit_proofs,
    first_seen_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    receipt_status smallint CHECK (receipt_status IN (0, 1)),
    block_number bigint,
    block_hash text,
    gas_used bigint,
    effective_gas_price numeric(78,0),
    orphaned_at timestamptz
);
