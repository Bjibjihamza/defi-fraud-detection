# Data pipeline

Contract events and off-chain session records travel separately, are joined by transaction, and become one feature vector per event. All workers share a private Docker network with Anvil, Kafka and PostgreSQL.

The collector reads confirmed DeFiPlatform logs using the deployment manifest and ABI. A second service tails the simulator's append-only `sessions.jsonl` files. The enricher joins both streams by `(chain_id, tx_hash)` and processes events in block, transaction and log order. All services run on the same private Docker network as Anvil, Kafka and PostgreSQL.

| Topic | Record and Kafka key |
| --- | --- |
| `transactions.onchain` | Versioned DeFi event keyed by `chain_id:actor`. A rewind control record uses `chain_id:contract_address`. |
| `transactions.offchain` | Versioned session record keyed by `chain_id:tx_hash`. |
| `transactions.enriched` | Feature upsert or retraction keyed by `chain_id:actor`, with stable `message_id` and `event_id`. |
| `alerts.critical` | Critical alert envelope keyed by the alert ID. |

The topics have one partition and one replica on the local broker, with delete cleanup and unlimited local retention. Producers wait for broker acknowledgment with idempotence enabled. The enrichment consumer group commits explicit offsets after PostgreSQL commits. Each publisher drains a transactional outbox in sequence. A crash between broker acknowledgment and recording delivery can repeat a Kafka record. Consumers can deduplicate enriched records by `message_id` and use `event_id` to apply upserts and retractions.

## Storage and record formats

`stream-init` applies the versioned SQL migration in the `defi_stream` PostgreSQL schema and creates the topics. PostgreSQL stores timestamps as `TIMESTAMPTZ` with UTC connections and raw amounts, debt and loan IDs as `NUMERIC(78,0)`.

| Tables | Purpose |
| --- | --- |
| `wallets`, `sessions`, `transactions` | Wallet registry, session metadata and ordered canonical events. Events have a unique `(chain_id, tx_hash, log_index)` identity and indexed wallet history. |
| `loans`, `enriched_transactions` | Current loan balances and status, plus one feature vector per canonical event. |
| `checkpoints`, `collected_blocks`, `rewinds`, `orphaned_transactions` | Collection and publication progress, scanned block hashes and evidence of branch changes. |
| `session_files`, `outbox`, `rejected_messages` | Durable file offsets, message delivery state and invalid record positions. |

- On-chain events carry `schema_version`, `kind: "event"`, `revision`, `chain_id`, `tx_hash`, `block_number`, `block_hash`, `tx_index`, `log_index`, `block_timestamp`, `contract_address`, `operation`, `actor`, `recipient`, `amount_raw`, `loan_id` and `remaining_debt_raw`. Amounts and debt are decimal strings. The schema requires an integer version and normalizes equivalent UTC timestamps before deduplication.
- Session records carry `schema_version`, `chain_id`, `tx_hash`, `session_id`, `device_id` and `submitted_at`. The producer watches direct campaign directories with the configured deployment ID. Ground-truth files and nested archives stay outside the stream.
- Enriched records add `event_id`, `message_id`, `kind: "upsert"`, `features`, `context_missing`, and `session` (null if missing). An event waits up to `JOIN_WAIT_SECONDS` from its database arrival. A late session is stored for diagnosis while the original missing-context result is preserved. Kafka records with invalid schemas or keys are logged by source position.
- A changed block hash triggers a rewind to the latest common ancestor. The enricher records orphan identities, retracts emitted orphan events, rebuilds the surviving loan state, and processes the replacement branch. A node reset that replaces the deployment block requires a fresh campaign, schema and topic prefix.

Feature history is scoped to the actor and deployment and excludes the current event. Counts and distinct recipients use inclusive lower bounds at 60 seconds and one hour, respectively. `unique_recipients` counts distinct recipients over one hour, and `new_recipient` checks the actor's full prior history. `avg_amount` uses prior events of the same operation type. The average, ratio and elapsed time use null when their history is unavailable. `history_missing` indicates absent same-operation history. `active_loans` is measured before applying the current event. `operation_type` maps payment, issuance and repayment to 0, 1 and 2. Decimal arithmetic precedes explicit float conversion for the feature vector.

## The 11 model inputs

| Feature | Definition | Missing when |
|---|---|---|
| `amount` | Amount of the operation, in DUSD | Never |
| `avg_amount` | Mean of the wallet's earlier amounts for the same operation | No earlier operation of that type |
| `amount_ratio` | `amount` divided by `avg_amount` | No earlier operation of that type |
| `tx_count_1min` | Earlier operations of the wallet within 60 seconds | Never |
| `tx_count_1h` | Earlier operations of the wallet within one hour | Never |
| `time_since_last_tx` | Seconds of block time since the previous operation | First operation of the wallet |
| `unique_recipients` | Distinct recipients paid within one hour | Never |
| `new_recipient` | Recipient never paid before; always false for loans | Never |
| `active_loans` | Active loans just before the operation | Never |
| `operation_type` | 0 payment, 1 loan issued, 2 loan repaid | Never |
| `history_missing` | No earlier operation of the same type | Never |

The session is joined for context and traceability. It is not a model input. Implementation: [`feature_engineering.py`](../../processing/feature_engineering.py) and [`consumer.py`](../../processing/consumer.py).

## Simulated activity

The simulator signs real transactions through the contracts. Each run writes to `data/simulations/<run-id>/`.

Each run writes to `data/simulations/<run-id>/`. `sessions.jsonl` uses schema version 1 with `chain_id`, `tx_hash`, `session_id`, `device_id` and UTC `submitted_at`. Synthetic scenario names and expected labels are in `ground_truth.jsonl`, and failed submissions are logged to `failures.jsonl`. S5 and S6 share the same borrower, session and device within a run so those identifiers alone cannot reveal the loan origination label. The verifier writes `verification.json` with the decoded event records and sample proof transaction. These deployment and simulation directories are ignored by Git.

| DeFi event | Fields read from the log |
| --- | --- |
| `Payment` | `actor`, `recipient`, `amount` |
| `LoanIssued` | `actor`, `loanId`, `amount` |
| `LoanRepaid` | `actor`, `loanId`, `amount`, `remainingDebt` |

Consumers can correlate the logs and sessions by `(chain_id, tx_hash)` and identify an event by `(chain_id, tx_hash, log_index)`. The verification report includes the block hash, timestamp and contract address. Raw amounts and remaining debt are serialized as decimal strings. Token transfers, approvals, pool funding and `ProofAnchored` fall outside the three-event scoring stream.

| Scenario | Activity | Label |
|---|---|---|
| S1 | Varied payments to familiar recipients with normal intervals | Normal |
| S2 | Payments substantially larger than the normal range | Anomalous |
| S3 | Payments clustered a few block seconds apart | Anomalous |
| S4 | Payments to distinct new recipients | Anomalous |
| S5 | Loan origination followed by a partial and a full repayment | Normal |
| S6 | Repeated loan requests by one borrower within the per-loan cap | Anomalous |

Scenario labels stay in separate files. They never enter a stream, a feature vector or an API response.
