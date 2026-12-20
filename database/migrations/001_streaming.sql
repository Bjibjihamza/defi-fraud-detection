CREATE TABLE stream_config (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    chain_id bigint NOT NULL,
    contract_address text NOT NULL,
    deployment_hash text NOT NULL,
    token_decimals integer NOT NULL CHECK (token_decimals BETWEEN 0 AND 255)
);
CREATE TABLE wallets (
    chain_id bigint NOT NULL,
    address text NOT NULL,
    PRIMARY KEY (chain_id, address)
);
CREATE TABLE sessions (
    chain_id bigint NOT NULL,
    tx_hash text NOT NULL,
    session_id text NOT NULL,
    device_id text NOT NULL,
    submitted_at timestamptz NOT NULL,
    received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (chain_id, tx_hash)
);
CREATE TABLE transactions (
    event_id text PRIMARY KEY,
    chain_id bigint NOT NULL,
    tx_hash text NOT NULL,
    log_index integer NOT NULL,
    block_number bigint NOT NULL,
    tx_index integer NOT NULL,
    block_hash text NOT NULL,
    block_timestamp timestamptz NOT NULL,
    contract_address text NOT NULL,
    actor text NOT NULL,
    recipient text,
    operation text NOT NULL CHECK (operation IN ('PAYMENT', 'LOAN_ISSUED', 'LOAN_REPAID')),
    amount_raw numeric(78,0) NOT NULL CHECK (amount_raw > 0),
    loan_id numeric(78,0) CHECK (loan_id > 0),
    remaining_debt_raw numeric(78,0) CHECK (remaining_debt_raw >= 0),
    revision bigint NOT NULL,
    received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    context_deadline timestamptz NOT NULL,
    UNIQUE (chain_id, tx_hash, log_index),
    FOREIGN KEY (chain_id, actor) REFERENCES wallets,
    FOREIGN KEY (chain_id, recipient) REFERENCES wallets
);
CREATE INDEX transaction_order ON transactions
    (chain_id, contract_address, block_number, tx_index, log_index);
CREATE INDEX wallet_history ON transactions
    (chain_id, contract_address, actor, block_timestamp, block_number, tx_index, log_index);
CREATE TABLE loans (
    chain_id bigint NOT NULL,
    contract_address text NOT NULL,
    loan_id numeric(78,0) NOT NULL,
    borrower text NOT NULL,
    principal numeric(78,0) NOT NULL CHECK (principal > 0),
    remaining_debt numeric(78,0) NOT NULL CHECK (remaining_debt BETWEEN 0 AND principal),
    status text GENERATED ALWAYS AS (CASE WHEN remaining_debt = 0 THEN 'REPAID' ELSE 'ACTIVE' END) STORED,
    PRIMARY KEY (chain_id, contract_address, loan_id),
    FOREIGN KEY (chain_id, borrower) REFERENCES wallets
);
CREATE INDEX active_wallet_loans ON loans (chain_id, contract_address, borrower) WHERE remaining_debt > 0;
CREATE TABLE checkpoints (
    chain_id bigint NOT NULL,
    contract_address text NOT NULL,
    scanned_block bigint NOT NULL,
    published_block bigint NOT NULL,
    revision bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (chain_id, contract_address)
);
CREATE TABLE collected_blocks (
    chain_id bigint NOT NULL,
    contract_address text NOT NULL,
    block_number bigint NOT NULL,
    block_hash text NOT NULL,
    PRIMARY KEY (chain_id, contract_address, block_number)
);
CREATE TABLE rewinds (
    chain_id bigint NOT NULL,
    contract_address text NOT NULL,
    revision bigint NOT NULL,
    ancestor bigint NOT NULL,
    PRIMARY KEY (chain_id, contract_address, revision)
);
CREATE TABLE enriched_transactions (
    event_id text PRIMARY KEY REFERENCES transactions ON DELETE CASCADE,
    context_missing boolean NOT NULL,
    features jsonb NOT NULL,
    enriched_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE session_files (
    path text PRIMARY KEY,
    byte_offset bigint NOT NULL
);
CREATE TABLE outbox (
    seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    message_id text UNIQUE NOT NULL,
    topic text NOT NULL,
    message_key text NOT NULL,
    payload jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    sent_at timestamptz
);
CREATE INDEX pending_outbox ON outbox (topic, seq) WHERE sent_at IS NULL;
CREATE TABLE rejected_messages (
    source text NOT NULL,
    partition_id integer NOT NULL,
    position bigint NOT NULL,
    reason text NOT NULL,
    rejected_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (source, partition_id, position)
);
CREATE TABLE orphaned_transactions (
    event_id text NOT NULL,
    revision bigint NOT NULL,
    block_hash text NOT NULL,
    orphaned_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (event_id, revision)
);
