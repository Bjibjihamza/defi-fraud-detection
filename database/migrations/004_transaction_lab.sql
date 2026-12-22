-- Keep the existing queue and its single-active-run index shared with Streamlit.
ALTER TABLE simulation_runs ADD COLUMN lab_request jsonb;
ALTER TABLE simulation_runs DROP CONSTRAINT simulation_runs_scenario_check;
ALTER TABLE simulation_runs DROP CONSTRAINT simulation_runs_count_check;
ALTER TABLE simulation_runs DROP CONSTRAINT simulation_runs_planned_transactions_check;
ALTER TABLE simulation_runs ADD CHECK (
    (lab_request IS NULL AND scenario IN ('S1','S2','S3','S4','S5','S6')
        AND count=3 AND planned_transactions IN (3,9))
    OR (lab_request IS NOT NULL AND scenario IN ('MANUAL','MIXED','S1','S2','S3','S4','S5','S6')
        AND count BETWEEN 1 AND 8 AND planned_transactions BETWEEN 1 AND 32)
);

CREATE TABLE lab_steps (
    run_id uuid NOT NULL REFERENCES simulation_runs,
    position integer NOT NULL CHECK (position BETWEEN 1 AND 32),
    operation text NOT NULL CHECK (operation IN ('PAYMENT','LOAN_ISSUED','LOAN_REPAID')),
    actor text NOT NULL,
    recipient text,
    amount_raw numeric(78,0) NOT NULL CHECK (amount_raw > 0),
    loan_id numeric(78,0),
    state text NOT NULL CHECK (state IN ('PREPARING','SUBMITTED','MINED','FAILED','INCOMPLETE')),
    error text,
    tx_hash text UNIQUE CHECK (tx_hash ~ '^0x[0-9a-f]{64}$'),
    submitted_at timestamptz,
    receipt_at timestamptz,
    block_number bigint,
    block_hash text,
    PRIMARY KEY (run_id,position)
);
CREATE INDEX lab_recent_runs ON simulation_runs (created_at DESC,run_id DESC) WHERE lab_request IS NOT NULL;
CREATE INDEX lab_event_observation ON outbox ((payload->>'tx_hash'),(payload->>'block_hash'))
    WHERE payload->>'kind'='event';
