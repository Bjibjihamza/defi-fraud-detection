CREATE TABLE simulation_runs (
    run_id uuid PRIMARY KEY,
    scenario text NOT NULL CHECK (scenario IN ('S1','S2','S3','S4','S5','S6')),
    seed integer NOT NULL CHECK (seed >= 0),
    count integer NOT NULL CHECK (count = 3),
    planned_transactions integer NOT NULL CHECK (planned_transactions IN (3,9)),
    status text NOT NULL CHECK (status IN ('QUEUED','RUNNING','SUCCEEDED','FAILED')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    started_at timestamptz,
    finished_at timestamptz,
    error text
);
CREATE UNIQUE INDEX single_active_simulation ON simulation_runs ((true))
    WHERE status IN ('QUEUED','RUNNING');
CREATE INDEX simulation_runs_recent ON simulation_runs (created_at DESC, run_id DESC);

CREATE TABLE simulation_transactions (
    run_id uuid NOT NULL REFERENCES simulation_runs,
    position integer NOT NULL CHECK (position > 0),
    tx_hash text NOT NULL CHECK (tx_hash ~ '^0x[0-9a-f]{64}$'),
    PRIMARY KEY (run_id, position),
    UNIQUE (run_id, tx_hash)
);
CREATE TABLE simulation_runner (
    singleton boolean PRIMARY KEY CHECK (singleton),
    last_seen timestamptz NOT NULL
);
