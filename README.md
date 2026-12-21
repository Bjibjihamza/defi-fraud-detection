# DeFi fraud detection

Academic prototype for real-time fraud detection in DeFi transactions, with machine learning and on-chain audit proofs. The technical specification, `Cahier_des_charges_technique_Groupe4.pdf`, is local project documentation under `docs/`. The stack covers local infrastructure, DeFi simulation, streaming enrichment and offline anomaly detection.

## Local infrastructure

Phase 1 uses Docker Desktop with WSL integration and Docker Compose. It was verified on Ubuntu 22.04 under WSL 2 with Docker Engine 29.9.2, Compose v5.6.1, Foundry v1.11.0 and Python 3.10.12. The design document targets Ubuntu 24.04 and Python 3.12 for the full project. Python 3 is used here to generate the local database password.

| Service | Official image | Address inside Compose |
| --- | --- | --- |
| Anvil | `ghcr.io/foundry-rs/foundry:v1.11.0` | `http://anvil:8545` |
| Apache Kafka, single-node KRaft | `apache/kafka:4.1.2` | `kafka:9092` |
| PostgreSQL | `postgres:17.11-bookworm` | `postgres:5432` |

All three services share an isolated Docker network. Ports are unpublished, so run the verification commands through Compose. Anvil uses chain ID `31337` and the standard development accounts. Kafka uses one process as both broker and controller. Each service has a named volume.

### Start

Run from the repository root. The first command creates `.env` with a generated password if the file is absent. If you copied the example manually, fill in `POSTGRES_PASSWORD` before startup. Keep `.env` and any key files local. PostgreSQL reads the initial database, user and password settings when its data volume is empty.

```bash
if [ ! -e .env ]; then
  (
    umask 077
    local_db_password=$(python3 -c 'import secrets; print(secrets.token_hex(24))') || exit
    sed "s/^POSTGRES_PASSWORD=$/POSTGRES_PASSWORD=$local_db_password/" .env.example > .env
  )
fi
docker compose --profile local config --quiet
docker compose --profile local pull
docker compose --profile local up --wait --wait-timeout 120
docker compose --profile local ps
```

The `local` profile enables Anvil. An internet connection is needed for the initial image pull. The running services communicate over the private network.

### Verify

Query the Ethereum RPC. Expect chain ID `31337` with the example configuration and an integer block height.

```bash
docker compose --profile local exec -T anvil cast chain-id --rpc-url http://anvil:8545
docker compose --profile local exec -T anvil cast block-number --rpc-url http://anvil:8545
```

Connect to PostgreSQL over TCP with the configured credentials and execute a query. Expect `1`.

```bash
docker compose exec -T postgres sh -ec '
  PGPASSWORD="$POSTGRES_PASSWORD" psql -h postgres -U "$POSTGRES_USER" \
    -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -Atc "SELECT 1"
'
```

Create a temporary Kafka topic, publish one message with broker acknowledgement, then consume and compare it. Expect `phase-1-ok`. Application topics are defined in §7 of the technical specification.

```bash
docker compose exec -T kafka sh -ec '
  topic="phase1-smoke-$(date +%s)-$$"
  bin=/opt/kafka/bin
  "$bin/kafka-topics.sh" --bootstrap-server kafka:9092 --create \
    --topic "$topic" --partitions 1 --replication-factor 1
  printf "%s\n" phase-1-ok | "$bin/kafka-console-producer.sh" \
    --bootstrap-server kafka:9092 --topic "$topic" --producer-property acks=all
  message=$("$bin/kafka-console-consumer.sh" --bootstrap-server kafka:9092 \
    --topic "$topic" --from-beginning --max-messages 1 --timeout-ms 15000)
  test "$message" = phase-1-ok
  printf "%s\n" "$message"
  "$bin/kafka-topics.sh" --bootstrap-server kafka:9092 --delete --topic "$topic"
'
```

If a service fails to start, inspect its status and logs.

```bash
docker compose --profile local ps -a
docker compose --profile local logs --tail=100 anvil kafka postgres
```

### Stop

```bash
docker compose --profile local down
```

Shutdown preserves the named volumes. Anvil writes its state every 30 seconds and on graceful shutdown. The next startup loads that snapshot. Use `docker compose --profile local down --volumes` only to start a fresh local campaign, since it deletes the Anvil state, Kafka topics and PostgreSQL database.

## Blockchain and transaction simulation

### Contracts

| Contract | Behavior |
| --- | --- |
| `DemoToken` | ERC-20 named DUSD with 18 decimals. Only accounts with `MINTER_ROLE` can mint. |
| `DeFiPlatform` | Transfers approved DUSD between wallets, accepts pool funding and issues principal-only loans. Only the borrower can repay. Partial repayments leave the loan active, and full repayment closes it. The admin can set the per-loan cap. |
| `AuditRegistry` | Allows an account with `AUDITOR_ROLE` to record one immutable proof per `bytes32` alert ID. Anyone can retrieve the event identifier digest, proof digest and issuer. |

The local deployment uses separate Anvil accounts for administration and audit, provisions three simulator wallets with 100,000 DUSD each, funds the pool with 50,000 DUSD and sets a 500 DUSD cap per loan. The simulator wallets approve the deployed platform during provisioning. All transactions use unlocked development accounts on the private Compose network.

### Build, deploy and run

Run from the repository root after starting the local stack. The dependency installer checks the pinned commits for OpenZeppelin Contracts v5.4.0 and forge-std v1.9.7. Foundry compiles with Solidity 0.8.30. The one-off simulator container uses Python 3.12.16 and the pinned Web3.py 7.14.1 dependency set.

```bash
bash blockchain/script/install-deps.sh
forge build --root blockchain
forge test --root blockchain

mkdir -p data
export LOCAL_UID=$(id -u) LOCAL_GID=$(id -g)
phase2=(docker compose -f docker-compose.yml -f infrastructure/compose.phase2.yml --profile local --profile phase2)
"${phase2[@]}" build simulator
"${phase2[@]}" run --rm simulator blockchain.script.deploy_local --deployment-id local-demo
"${phase2[@]}" run --rm simulator simulator.generator \
  --deployment-id local-demo --run-id seed42 --seed 42 --count 4
"${phase2[@]}" run --rm simulator tests.verify_phase2 --run-id seed42
```

A deployment writes its addresses, ABIs, transaction hashes and DeFi start block to `data/deployments/<deployment-id>.json`. Use a fresh deployment for an independent campaign with fresh payment and loan history. Give each simulation a new run ID. Run verification while the campaign's historical state is available on the current Anvil instance.

The simulator defaults to all six scenarios. Pass `--scenarios S1 S5` to select a subset. `--count` is the number of operations per selected scenario, or the number of complete loan cycles for S5. S3 and S6 require at least two operations, and S4 requires at least three. The same seed, deployment settings, scenario order and count reproduce the actions and relative block intervals. Transaction hashes and wall-clock submission timestamps depend on the run. The simulator sets Anvil block timestamps to generate the planned intervals without waiting in real time.

| Scenario | Activity |
| --- | --- |
| S1 | Varied payments to familiar recipients with normal intervals |
| S2 | Payments substantially larger than the normal range |
| S3 | Payments clustered a few block seconds apart |
| S4 | Payments to distinct new recipients |
| S5 | Loan origination followed by a partial and a full repayment |
| S6 | Repeated loan requests by one borrower within the per-loan cap |

### Integration records

Each run writes to `data/simulations/<run-id>/`. `sessions.jsonl` uses schema version 1 with `chain_id`, `tx_hash`, `session_id`, `device_id` and UTC `submitted_at`. Synthetic scenario names and expected labels are in `ground_truth.jsonl`, and failed submissions are logged to `failures.jsonl`. S5 and S6 share the same borrower, session and device within a run so those identifiers alone cannot reveal the loan origination label. The verifier writes `verification.json` with the decoded event records and sample proof transaction. These deployment and simulation directories are ignored by Git.

| DeFi event | Fields read from the log |
| --- | --- |
| `Payment` | `actor`, `recipient`, `amount` |
| `LoanIssued` | `actor`, `loanId`, `amount` |
| `LoanRepaid` | `actor`, `loanId`, `amount`, `remainingDebt` |

Consumers can correlate the logs and sessions by `(chain_id, tx_hash)` and identify an event by `(chain_id, tx_hash, log_index)`. The verification report includes the block hash, timestamp and contract address. Raw amounts and remaining debt are serialized as decimal strings. Token transfers, approvals, pool funding and `ProofAnchored` fall outside the three-event scoring stream.

### Verified local results

Foundry passed 23 tests, including 256 fuzz cases for partial and full repayment. The seed-42 campaign mined 32 successful transactions on chain 31337 and emitted 16 `Payment`, 8 `LoanIssued` and 8 `LoanRepaid` events. A second run reproduced all 32 actions and relative block timestamps. The verifier checked the corresponding session records, exact DUSD balance changes and loan status at each receipt block. It also read back the sample `ProofAnchored` entry and matched its digest to the original file bytes.

## Real-time data pipeline

The Phase 3 collector reads confirmed DeFiPlatform logs using the deployment manifest and ABI. A second service tails the simulator's append-only `sessions.jsonl` files. The enricher joins both streams by `(chain_id, tx_hash)` and processes events in block, transaction and log order. All services run on the same private Docker network as Anvil, Kafka and PostgreSQL.

| Topic | Record and Kafka key |
| --- | --- |
| `transactions.onchain` | Versioned DeFi event keyed by `chain_id:actor`. A rewind control record uses `chain_id:contract_address`. |
| `transactions.offchain` | Versioned session record keyed by `chain_id:tx_hash`. |
| `transactions.enriched` | Feature upsert or retraction keyed by `chain_id:actor`, with stable `message_id` and `event_id`. |
| `alerts.critical` | Reserved topic. |

The topics have one partition and one replica on the local broker, with delete cleanup and unlimited local retention. Producers wait for broker acknowledgment with idempotence enabled. The enrichment consumer group commits explicit offsets after PostgreSQL commits. Each publisher drains a transactional outbox in sequence. A crash between broker acknowledgment and recording delivery can repeat a Kafka record. Consumers can deduplicate enriched records by `message_id` and use `event_id` to apply upserts and retractions.

### Storage and record formats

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

### Start and verify Phase 3

Use the live `data/deployments/phase2-reference.json` and `data/simulations/phase2-reference/sessions.jsonl` to replay the accepted reference. On a fresh checkout, first deploy and run a campaign using the Phase 2 instructions, then set `STREAM_DEPLOYMENT` to that deployment ID. Choose a new `STREAM_SCHEMA` and a matching unique `STREAM_TOPIC_PREFIX` (ending in a dot) for an independent stream on the same broker. Defaults are `defi_stream`, the unprefixed topic names above, `CHAIN_CONFIRMATIONS=0` and `JOIN_WAIT_SECONDS=5`. With positive confirmations, the latest events become eligible as further blocks are mined.

```bash
export LOCAL_UID=$(id -u) LOCAL_GID=$(id -g)
phase3=(docker compose -f docker-compose.yml -f infrastructure/compose.phase3.yml --profile local --profile phase3)
"${phase3[@]}" build stream-init
"${phase3[@]}" up --no-build -d --wait --wait-timeout 90 collector session-producer enricher
"${phase3[@]}" ps -a

"${phase3[@]}" run --rm --no-deps -v "$PWD/tests:/workspace/tests:ro" \
  stream-init unittest tests.test_phase3
"${phase3[@]}" run --rm --no-deps -v "$PWD/tests:/workspace/tests:ro" \
  -v "$PWD/data/simulations:/workspace/data/simulations:ro" \
  stream-init tests.verify_phase3 --campaign phase2-reference
```

To verify continuous collection, start a new simulator run against the same deployment. The existing producer and collector pick up the appended sessions and new logs. Use a fresh run ID on each invocation.

```bash
docker compose -f docker-compose.yml -f infrastructure/compose.phase2.yml \
  -f infrastructure/compose.phase3.yml --profile local --profile phase2 --profile phase3 \
  run --rm --no-deps simulator simulator.generator \
  --deployment-id phase2-reference --run-id phase3-demo --seed 73 --scenarios S1 S5 --count 2

"${phase3[@]}" run --rm --no-deps -v "$PWD/tests:/workspace/tests:ro" \
  -v "$PWD/data/simulations:/workspace/data/simulations:ro" \
  stream-init tests.verify_phase3 --campaign phase3-demo
```

Use `"${phase3[@]}" stop collector session-producer enricher` to pause the pipeline. Start the same services again to resume from saved offsets and checkpoints. Keep the Compose files together when running both phases to avoid Compose's orphan-service warning.

The reference validation matched all 32 accepted logs and session records. Kafka held 32 on-chain records, 32 sessions and 32 feature upserts. Database ingestion to enrichment averaged 231 ms (p95 255 ms) for that backfill. For the next eight live events, the same interval averaged 118 ms (p95 132 ms). These figures use database wall-clock timestamps. Anvil block timestamps follow the simulator's seeded timeline.

The isolated integration test in `tests/exercise_phase3.py` covered both arrival orders, duplicates, invalid messages, missing and late context, orphan retractions and loan-state reconstruction. A disposable Anvil rollback produced an upsert, a retraction and a replacement upsert. The PostgreSQL checkpoints survived worker restart, and replaying an unsent outbox row preserved its feature record and message ID.

## Offline anomaly detection

Phase 4 generates synthetic DeFi histories, fits an Isolation Forest and a statistical baseline, and scores records using a frozen artifact. The model commands run in a Python 3.12.16 container with pinned dependencies and networking disabled. The running enricher still publishes feature records independently.

### Generate, train and evaluate

Run these commands from the repository root in Bash. Each generation, training and evaluation command expects a fresh output directory. Use new paths to repeat an experiment you want to retain.

```bash
mkdir -p data/ml
docker build -f infrastructure/ml.Dockerfile -t defi-fraud-ml:phase4 .
ml=(docker run --rm --network none --user "$(id -u):$(id -g)" \
  -v "$PWD/data/ml:/workspace/data/ml" defi-fraud-ml:phase4)

"${ml[@]}" machine_learning.generate_dataset --seed 202604 --output data/ml/phase4-dataset
"${ml[@]}" machine_learning.train --seed 731 --dataset data/ml/phase4-dataset \
  --output data/ml/phase4-model
"${ml[@]}" machine_learning.evaluate --artifact data/ml/phase4-model/model.joblib \
  --dataset data/ml/phase4-dataset --output data/ml/phase4-evaluation
"${ml[@]}" unittest -v tests.test_phase4
```

The dataset manifest identifies it as `synthetic_offline` and records campaign seeds, counts and synthetic chain ID `313370004`. Each split has independent wallets, campaigns and event IDs. Payments and loans vary with wallet profiles. Normal activity includes large payments, batches, new recipients and overlapping loans, so the scenarios overlap on their intended signals. Each wallet has a normal warm-up history before scored records. `events.jsonl` and `sessions.jsonl` include warm-up data in the existing wire formats. `enriched.jsonl` contains scored rows only. `ground_truth.jsonl` holds scenario IDs and labels separately, linked by event ID. These files are for offline experiments.

Feature calculation calls the same point-in-time function as the enricher, before applying the current payment or loan update to history. The model matrix only includes the 11 declared features. Wallet, transaction and session identifiers, scenario and split names, campaign seeds, and absolute timestamps stay outside the matrix. Relative time and prior transaction counts remain behavioral features. Full-size generation repeated byte-for-byte, and recomputation from raw history matched all 15,000 feature vectors.

### Models and calibration

The Isolation Forest uses 200 trees, a 512-row subsample, all features per tree, no bootstrap, automatic contamination and seed 731. Numerical features undergo `log1p`, training-median imputation with missingness indicators, then robust scaling. Booleans pass through and operation type uses fixed one-hot columns. The rule baseline takes the maximum ratio to the training 95th percentile for the operation across amount, amount ratio, and one-minute and one-hour counts.

The training command fits both detectors and preprocessing on the normal training split. It uses validation scores to map each model's raw anomaly score linearly between its validation 1st and 99th percentiles, clipped to 0–100. The elevated cutoff maximizes validation F1, with ties favoring a lower false-positive rate and a higher cutoff. The critical cutoff is above elevated and maximizes validation recall at a validation false-positive rate of at most 2%. The risk indicator expresses relative anomaly severity. It does not estimate the probability of fraud. Evaluation loads the frozen artifact and checks that test campaigns are disjoint from fit and validation campaigns.

The artifact directory contains `model.joblib` and `metadata.json` with the learned preprocessing, feature order, thresholds, dependency versions and provenance. Load joblib artifacts from a trusted source. The evaluation directory contains `metrics.json`, `precision_recall.png` and `confusion_matrices.png`. Metrics include both alert cutoffs and breakdowns by scenario, operation and campaign. Single-class groups have undefined average precision.

### Observed held-out results

| Split | Campaigns | Normal | Anomalous | Warm-up events excluded |
| --- | ---: | ---: | ---: | ---: |
| Train | 8 | 10,000 | 0 | 2,048 |
| Validation | 4 | 1,441 | 559 | 1,040 |
| Test | 6 | 2,201 | 799 | 1,203 |

| Detector | Elevated / critical cutoff | Precision | Recall | F1 | PR-AUC (AP) | False-positive rate | Confusion counts (TN, FP, FN, TP) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| Isolation Forest | 16.36 / 86.90 | 28.87% | 83.73% | 0.429 | 0.407 | 74.88% | 553, 1,648, 130, 669 |
| Statistical rules | 28.78 / 66.25 | 48.95% | 58.57% | 0.533 | 0.519 | 22.17% | 1,713, 488, 331, 468 |

The metrics in the table use the elevated cutoff. At the critical cutoff, Isolation Forest reached 73.20% precision, 8.89% recall and 1.18% false positives. The baseline reached 81.72% precision, 9.51% recall and 0.77% false positives. Isolation Forest showed 100% elevated recall for unusual loan originations because it flagged every test loan issuance and repayment, including the normal ones. Both models exceeded the 26.63% positive-class fraction in average precision. Across 100 held-out label shuffles, mean AP was 0.267 for Isolation Forest and 0.268 for the baseline. The elevated Isolation Forest cutoff produces too many false positives for operational alerting in this experiment.

### Score a live-record snapshot without joining the streaming consumer group

With Phase 3 running, read the 43-record reference snapshot directly from partition 0 and score it offline. The Kafka command reads by offset and leaves the enricher's consumer group offsets alone.

```bash
mkdir -p data/ml/phase4-live
docker compose exec -T kafka /opt/kafka/bin/kafka-console-consumer.sh \
  --bootstrap-server kafka:9092 --topic transactions.enriched \
  --partition 0 --offset earliest --max-messages 43 --timeout-ms 15000 \
  > data/ml/phase4-live/enriched.jsonl

"${ml[@]}" machine_learning.predict --artifact data/ml/phase4-model/model.joblib \
  --input data/ml/phase4-live/enriched.jsonl > data/ml/phase4-live/predictions.jsonl
docker run --rm --network none --user "$(id -u):$(id -g)" \
  -v "$PWD/data/ml:/workspace/data/ml:ro" \
  -e PHASE4_LIVE_RECORDS=data/ml/phase4-live/enriched.jsonl \
  -e PHASE4_ARTIFACT=data/ml/phase4-model/model.joblib \
  defi-fraud-ml:phase4 unittest -v tests.test_phase4
```

`machine_learning.predict.predict(artifact, enriched_record)` returns the risk score, severity and model version. All 43 live upserts scored deterministically across batch and single-record inference and artifact reloads. The sample had 30 elevated and 13 critical scores. These records have no fraud labels and validate interface compatibility only. The evaluation represents synthetic behaviors and local test data, so the thresholds are experimental.

### Phase 4 improvement study

The original dataset, model, test metrics and live predictions remain under `data/ml/phase4-{dataset,model,evaluation,live}/`. The study uses the original 10,000 normal rows for both Isolation Forest approaches and the statistical baseline. A separate set of 12 labeled synthetic campaigns trains the Random Forest. All study splits use the original scenario generator and the same 11 point-in-time features.

```bash
docker build -f infrastructure/ml.Dockerfile -t defi-fraud-ml:phase4-study .
study=(docker run --rm --network none --user "$(id -u):$(id -g)" \
  -v "$PWD/data/ml:/workspace/data/ml" defi-fraud-ml:phase4-study)
root=data/ml/phase4-study

"${study[@]}" machine_learning.study_dataset --output "$root/data" --split supervised
"${study[@]}" machine_learning.study_dataset --output "$root/data" --split validation
"${study[@]}" machine_learning.study fit --original data/ml/phase4-dataset \
  --data "$root/data" --output "$root/frozen"
"${study[@]}" machine_learning.study_dataset --output "$root/data" --split test \
  --frozen "$root/frozen"
"${study[@]}" machine_learning.study test --data "$root/data" --frozen "$root/frozen" \
  --output "$root/results"
"${study[@]}" machine_learning.study_diagnostics --original data/ml/phase4-dataset \
  --original-model data/ml/phase4-model/model.joblib --data "$root/data" \
  --frozen "$root/frozen" --live data/ml/phase4-live/enriched.jsonl --output "$root/diagnostics"
"${study[@]}" machine_learning.predict --artifact "$root/frozen/model.joblib" \
  --input data/ml/phase4-live/enriched.jsonl
```

| Study split | Campaigns | Normal | Anomalous |
| --- | ---: | ---: | ---: |
| Supervised training | 12 | 8,685 | 3,315 |
| Validation | 8 | 2,878 | 1,122 |
| Final test | 10 | 4,440 | 1,560 |

Each detector learns preprocessing from its training rows. The operation-specific Isolation Forests fit separate transforms and estimators for payments, loan originations and repayments. Operation type routes the record to its detector. The Random Forest uses 300 trees, maximum depth 10, minimum leaf size 12, square-root feature sampling, balanced subsample weights and seed 731.

Each score is the percentage of normal validation scores for the same operation that are strictly lower than the raw score. This conservatively handles ties. Elevated and critical thresholds are 95 and 99 on that scale, corresponding to validation false-positive budgets of 5% and 1% per operation. The original global Isolation Forest had a pooled F1 cutoff of 16.36. It flagged every normal training loan issuance and repayment at that operating point, and every normal loan operation in the original test. The original normal-test median risk was 20.80 for payments, 54.24 for loan originations and 50.57 for repayments. Normal loans had distinct feature distributions even during training. Median origination amount was 145.37 DUSD versus 59.24 DUSD for payments, and normal repayments typically followed 486 seconds after the preceding operation with one active loan, versus 185 seconds and zero active loans for payments. Pooled preprocessing and one cutoff left these operation-specific score distributions unaccounted for.

Random Forest was frozen before generating the test split. It achieved the highest validation recall among the ML candidates at the elevated budget. Its validation recall was 32.44% at 4.93% false positives, compared with 18.45% for the per-operation forests and 17.74% for the global forest at the same observed false-positive rate. The statistical baseline reached 12.39% recall at 3.06% false positives because tied scores left part of its budget unused.

| Detector | Elevated precision | Elevated recall | Elevated F1 | AP | Elevated FPR | Critical precision | Critical recall | Critical F1 | Critical FPR |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Global Isolation Forest | 59.42% | 16.99% | 0.264 | 0.467 | 4.08% | 69.90% | 4.62% | 0.087 | 0.70% |
| Per-operation Isolation Forests | 60.78% | 18.97% | 0.289 | 0.454 | 4.30% | 66.67% | 3.33% | 0.063 | 0.59% |
| Random Forest | 70.96% | 32.12% | 0.442 | 0.588 | 4.62% | 85.76% | 18.14% | 0.299 | 1.06% |
| Statistical baseline | 62.50% | 12.18% | 0.204 | 0.442 | 2.57% | 67.61% | 3.08% | 0.059 | 0.52% |

These are results on the new holdout. The original 74.88% elevated false-positive rate came from a different holdout and a pooled F1 decision rule. `results/metrics.json` contains each confusion matrix and operation, scenario and campaign breakdowns. A descriptive test ROC comparison at exactly 5% FPR gave recall of 21.28%, 20.13%, 33.41% and 20.85% for global Isolation Forest, per-operation Isolation Forests, Random Forest and baseline, respectively. The matched-FPR calculation left the frozen thresholds unchanged.

`diagnostics/diagnostics.json` contains data-quality and shift checks. Regeneration reproduced all new files byte-for-byte, and feature recomputation from chronological history matched all 37,000 original and study rows. The original and study splits had disjoint event, actor, contract and session identifiers. The 43 unlabeled local records validated the prediction interface and revealed a cadence shift. All 12 local repayments followed their previous operation by 60 seconds, compared with a 526-second median for synthetic test repayments. The selected model scored seven local repayments critical and five elevated. Repayment anomaly recall remains unmeasured because every synthetic repayment carries a normal label.

The selected model missed 1,059 of 1,560 test anomalies at the elevated cutoff and 1,277 at the critical cutoff. The 1% critical false-positive budget applies per operation on validation. The observed test rate was 1.06% overall and 1.11% for payments. The live records supply compatibility and distribution evidence only.

Use `data/ml/phase4-study/frozen/model.joblib` for the selected Random Forest `random_forest-v2-2d1e66f40d4c`. The reusable inference interface also loads the original artifact. Both model versions and all study datasets and reports remain local.

## Real-time inference and audit proofs

On the private local network, the ML worker consumes `transactions.enriched` with group `phase5-inference-v1`. It validates each envelope against the canonical enrichment stored by Phase 3 and scores it with the read-only Random Forest artifact `random_forest-v2-2d1e66f40d4c`. The worker checks the approved file checksum before loading joblib. The operation-specific validation ranks and thresholds remain frozen. The elevated rank is 95 and the critical rank is 99.

| Storage or message | Contract |
| --- | --- |
| `prediction_events`, `predictions` | Immutable event and feature snapshots keyed by event ID and revision, with prediction identity extended by model version. The current prediction has a unique index. Scores, thresholds, decision times and measured scoring time are persisted. |
| `alerts`, `prediction_retractions` | One alert per elevated or critical prediction. A retraction marks the old prediction and alert. The replacement has a separate revision and history. |
| `alerts.critical` | Schema-v1 `critical` envelope keyed by the alert ID, with event ID, revision and model version. The prediction, alert and Kafka outbox row commit in one transaction. |
| `audit_proofs`, `audit_attempts` | Durable audit queue, evidence fingerprint, receipt metadata and history of actual anchoring transactions. The audit consumer group is `phase5-audit-v1`. |

Both consumer groups commit offsets after PostgreSQL commits. Stable IDs make replay idempotent. A critical envelope refers to a previously persisted alert. Both the current database revision and its canonical Anvil block hash must match before sending an audit transaction.

### Evidence and anchoring

The alert ID is the lowercase, `0x`-prefixed SHA-256 of the canonical JSON array `["defi-alert-v1", event_id, model_version, revision, block_hash]`. The registry's bytes32 event identifier is SHA-256 of the UTF-8 event ID string. Both are passed to the contract as 32-byte values.

The original evidence lives in `data/evidence/<alert-id-without-0x>.json`. Encoding uses UTF-8, sorted object keys, compact separators and one trailing LF. The document contains the alert and event identities, original chain and transaction metadata, exact decimal-string token amount, score, severity, threshold, model version, feature snapshot and UTC decision timestamp. The evidence is written without overwriting an existing file, and its SHA-256 digest commits to PostgreSQL before submission.

Audit work progresses through `PENDING`, `SUBMITTED`, `CONFIRMED` or `FAILED`. After an interrupted attempt the worker checks the registry first and reconciles the transaction receipt by alert ID. Retries retain the evidence and identity. The writer records gas used, effective gas price, issuer, transaction hash, block number and block hash. It uses the dedicated unlocked Anvil auditor from the deployment manifest. The simulator and writer share a lock so an audit transaction cannot consume a block timestamp reserved by the simulator.

A retraction preserves the prediction, evidence and audit history. If a chain rollback removes an already anchored proof, `anchor_orphaned_at` identifies the historical receipt. The verifier then reports current registry availability. The local workers use a private network and Anvil development accounts. The audit service is bound to the deployment manifest. Maintain the evidence storage alongside its database records.

### Run and verify

From the repository root, start Phase 3 using its documented commands. Ensure that the approved Phase 4 artifact and metadata exist under `data/ml/phase4-study/frozen/`. The reproduction workflow above regenerates that artifact with the same checksum. Phase 2 deployment creates the simulator's `.anvil.lock` file.

```bash
mkdir -p data/evidence
export LOCAL_UID=$(id -u) LOCAL_GID=$(id -g)
phase5=(docker compose -f docker-compose.yml -f infrastructure/compose.phase3.yml \
  -f infrastructure/compose.phase5.yml --profile local --profile phase3 --profile phase5)
"${phase5[@]}" build phase5-init
"${phase5[@]}" up --no-build -d --wait --wait-timeout 120 ml-worker audit-worker
"${phase5[@]}" ps -a

"${phase5[@]}" run --rm --no-deps -v "$PWD/tests:/workspace/tests:ro" \
  phase5-init unittest -v tests.test_phase5

"${phase5[@]}" run --rm --no-deps -v "$PWD/tests:/workspace/tests:ro" \
  -v "$PWD/data/ml/phase4-study/diagnostics/live_predictions.jsonl:/verification/phase4-predictions.jsonl:ro" \
  audit-worker tests.verify_phase5 > data/evidence/verification-report.json
```

The standalone verifier reads the file and AuditRegistry directly. Its statuses are `VERIFIED`, `MISMATCH`, `MISSING`, `PENDING` and `UNAVAILABLE`. Use `--confirmations` to require additional canonical blocks. The optional `--alert-id ... --local-status` uses the database to distinguish an unmined local job from a missing registry entry. `--compare` returns the bit difference between two file fingerprints.

```bash
alert_id=$(python3 -c 'import json; print(json.load(open("data/evidence/verification-report.json"))["verification"]["original"]["alert_id"])')
evidence="data/evidence/${alert_id#0x}.json"
"${phase5[@]}" run --rm --no-deps audit-worker audit.verifier "$evidence"
"${phase5[@]}" run --rm --no-deps audit-worker audit.verifier "$evidence" \
  --compare data/evidence/verification/one_digit_changed.json
"${phase5[@]}" run --rm --no-deps audit-worker audit.verifier \
  data/evidence/verification/one_digit_changed.json --alert-id "$alert_id"
```

`AUDIT_CONFIRMATIONS` defaults to zero additional blocks on local instant-mining Anvil. A positive setting requires further blocks to confirm the current proof. `AUDIT_RETRY_SECONDS` controls retry spacing. With Phase 2 artifacts and the images already built, `bash tests/exercise_phase5.sh` runs the real transaction failure, retry, duplicate delivery, restart and rollback checks in a disposable Compose project.

### Observed local run

All 43 reference events matched the frozen offline predictions exactly. They produced 25 normal, eight elevated and ten critical predictions. Six additional simulator events flowed through collection, enrichment and inference automatically, bringing totals to 49 predictions, 22 alerts and 14 confirmed proofs. All 14 evidence files matched the registry and PostgreSQL receipt records. One changed digit produced a digest mismatch and changed 118 of 256 digest bits. Missing, pending and unavailable verification states were exercised.

The six-event streaming run averaged 40.94 ms inside the scoring call (58.97 ms p95) and 294.88 ms from enrichment persistence to prediction persistence (400.60 ms p95). Its four critical alerts averaged 504.75 ms from alert to confirmation, including 342.46 ms before sending and 162.28 ms from submission start to receipt observation. No additional confirmation blocks were required. Receipt observation includes RPC and worker polling. Using wall-clock simulator submission timestamps with one-second precision, the mean submission-to-score interval was 1.14 s and submission-to-proof was 1.67 s. Simulated block timestamps are separate from these measurements. Successful anchors used 94,367–94,391 gas each, with effective gas prices of 1,000,000,008–1,000,000,014 wei in this run.

The disposable run recovered a mined failure after restoring the audit role. Duplicate delivery and restart recovered the same proof transaction. A chain rollback retained the old prediction and proof history, then produced revision 1 when the same simulator transaction was included on the replacement branch.

The model emits experimental anomaly scores. The synthetic test recall remains 32.12% elevated and 18.14% critical, and the synthetic data has no anomalous repayment labels. The local repayment cadence differs from the synthetic test distribution. The proof establishes file integrity and its registry record, while fraud assessment requires investigation.

## Phase 6 — Monitoring API and dashboard

FastAPI reads the current chain, enrichment, scoring and audit records from PostgreSQL. It checks the live AuditRegistry for evidence verification and queries Kafka for consumer lag. Streamlit renders the API responses in five views. Overview tracks canonical activity and infrastructure. Transactions exposes filters, event revisions and feature snapshots. Fraud Alerts displays experimental anomaly scores and the applicable thresholds. Blockchain Audit shows anchor records and verifies uploaded evidence. Simulation launches predefined campaigns and polls for receipts, predictions and alerts.

The API and dashboard bind to loopback. PostgreSQL, Kafka and Anvil stay on the existing internal Docker network. The dashboard calls the API server-side. The API can enqueue jobs in PostgreSQL, while a separate runner executes the existing simulator with a fixed entry point, the configured Anvil deployment, a stored random seed and three actions or loan cycles per run. The database allows only one queued or running dashboard job. The runner also shares the existing Anvil lock with the simulator and audit worker. Jobs interrupted after submission preserve recorded receipts and report failure so they can be inspected without replaying transactions.

### Start monitoring

Start with the local Phase 2 deployment, the frozen Phase 4 artifact and the Phase 3 and 5 configuration documented above. Run from the repository root.

```bash
phase6=(docker compose -f docker-compose.yml -f infrastructure/compose.phase3.yml \
  -f infrastructure/compose.phase5.yml -f infrastructure/compose.phase6.yml \
  --profile local --profile phase3 --profile phase5 --profile phase6)
"${phase6[@]}" config --quiet
"${phase6[@]}" build api dashboard
"${phase6[@]}" up -d --wait --wait-timeout 180 api simulation-runner dashboard
"${phase6[@]}" ps
```

Open the dashboard at [http://127.0.0.1:8501](http://127.0.0.1:8501) and the API docs at [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs). To stop the three monitoring services, run `"${phase6[@]}" stop dashboard api simulation-runner`. Their persisted jobs remain in PostgreSQL.

### API resources

| Method and path | Response and supported filters |
|---|---|
| `GET /health` | Local network, dependency reachability, Anvil head and Kafka lag by consumer group. A dependency outage can return HTTP 503 with the individual service statuses. |
| `GET /metrics` | Current operation, prediction, alert and proof counts, separate historical counts, UTC activity buckets, collector checkpoint and pipeline backlog. |
| `GET /transactions` | Paged events filtered by `wallet`, `operation`, `chain_id`, `tx_hash`, UTC `start` or exclusive `end`, and `scope` (`canonical`, `historical`, `all`). |
| `GET /transactions/{event_id}` | Event, features, predictions and orphan metadata. Set `revision` to inspect a specific version. |
| `GET /transactions/{event_id}/predictions` | Paged scoring history, including model version, thresholds, retraction time and canonical state. |
| `GET /alerts` | Paged alerts filtered by severity, `status` (`active`, `retracted`, `all`) or `proof_status`. |
| `GET /alerts/{alert_id}` | Alert and its exact event revision, prediction and linked proof. |
| `GET /proofs`, `GET /proofs/{alert_id}` | Persisted audit records with the original and anchoring references, digest and gas accounting. The list supports `status` and `scope`. |
| `POST /proofs/{alert_id}/verify` | Upload up to 64 KiB of original bytes. Accepts `application/json` or `application/octet-stream` and returns `VERIFIED`, `MISMATCH`, `PENDING`, `MISSING` or `UNAVAILABLE`. |
| `POST /simulations` | Queues a predefined scenario (`S1`–`S6`). Returns HTTP 202 with a status URL, or HTTP 409 when another dashboard job is active. |
| `GET /simulations`, `GET /simulations/{run_id}` | Recent jobs and execution detail. The run shows recorded receipts immediately and attaches pipeline results as they persist. |

Responses carry `schema_version: 1`. List resources take `limit` (1–100) and `offset`. The event identity is `chain_id:transaction_hash:log_index`. UTC dates are ISO 8601. Raw amounts, outstanding debt and gas prices are decimal strings. The dashboard applies the deployment's token decimal count for display. Current metrics include canonical rows and exclude orphaned anchors. Scored historical revisions retain full event snapshots. An event orphaned before scoring may have only block hash and revision metadata in the existing store.

### Verify evidence and run a simulation

Select a confirmed entry in Blockchain Audit and supply its original evidence file from `data/evidence/`, or call the API with the file bytes. Apply any modifications to a copy for a mismatch test.

```bash
alert_id=$(python3 -c 'import json, urllib.request; print(json.load(urllib.request.urlopen("http://127.0.0.1:8000/proofs?status=CONFIRMED&limit=1"))["items"][0]["alert_id"])')
curl -fsS -H 'Content-Type: application/json' \
  --data-binary "@data/evidence/${alert_id#0x}.json" \
  "http://127.0.0.1:8000/proofs/${alert_id}/verify"
```

Choose a scenario in Simulation and select **Launch simulation**. The page refreshes every three seconds and shows the submitted transactions, scores and alert IDs as the pipeline processes them. The equivalent API commands are:

```bash
run_id=$(curl -fsS -H 'Content-Type: application/json' \
  -d '{"scenario":"S1"}' http://127.0.0.1:8000/simulations \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)["run_id"])')
curl -fsS "http://127.0.0.1:8000/simulations/${run_id}"
```

Run the API checks without adding transactions, or explicitly launch one test run:

```bash
python3 -m tests.verify_phase6
python3 -m tests.verify_phase6 --launch S1
```

The optional browser test uses Chromium through Playwright. Add `--launch` only when you want the test to submit three development payments.

```bash
python -m pip install playwright==1.66.1
python -m playwright install --with-deps chromium
python -m tests.browse_phase6
```

All scores use the frozen Random Forest and operation-specific calibration. They are experimental anomaly indicators. Independent synthetic-test recall was 32.12% at elevated severity and 18.14% at critical severity. The test sets contain no anomalous repayments, and repayment behavior on the live local chain differs from the synthetic data. Keep these monitoring services on localhost for development use.

### Observed local validation

The Phase 5 baseline loaded as 49 canonical transactions and predictions, 22 alerts and 14 confirmed proofs. Launching high-value payments from the browser added three scored payments. A loan-cycle run started through the API added nine scored events, including six alerts and four confirmed proofs. A second launch during an active job returned HTTP 409. The live totals reached 61 predictions, 28 alerts and 18 confirmed proofs.

Chromium verified all five pages, their navigation, pagination, filters, record details, charts, evidence uploads and the 390-pixel mobile layout. The API returned the expected results for original and modified evidence, missing proofs, pending confirmations and unavailable dependencies. The original eight project services and the three monitoring services were healthy.

## Phase 6.1 — DeFi Sentinel

DeFi Sentinel is the React and TypeScript frontend foundation. Vite builds the app, Tailwind defines the shared styling, and React Router provides direct links to all seven workspaces. Live Overview uses Recharts for hourly activity and D3 for score distribution. Its metrics, transactions, alerts, confirmed proofs, and health come from the existing FastAPI service. It refreshes every ten seconds after each completed poll and retains the last successful results when a source fails.

The DeFi Transaction Lab, Live Transaction Network, Investigation Center, Blockchain Audit, Machine Learning & Data Quality, and Infrastructure Monitoring routes have development states. Their full workflows are reserved for later sub-phases. Streamlit continues to provide the Phase 6 workflows.

### Start Sentinel locally

With the Phase 6 stack running, build and start only the Sentinel service from the repository root:

```bash
sentinel=(docker compose -f docker-compose.yml -f infrastructure/compose.phase3.yml \
  -f infrastructure/compose.phase5.yml -f infrastructure/compose.phase6.yml \
  -f infrastructure/compose.phase6.1.yml \
  --profile local --profile phase3 --profile phase5 --profile phase6 --profile phase61)
"${sentinel[@]}" config --quiet
"${sentinel[@]}" build sentinel
"${sentinel[@]}" up -d --no-deps --wait sentinel
"${sentinel[@]}" ps
```

Open [DeFi Sentinel](http://127.0.0.1:3000) or [Streamlit](http://127.0.0.1:8501). Nginx serves the React app and proxies five read-only API routes under `/api/` on the same origin. The monitoring network connects Nginx to FastAPI. PostgreSQL, Kafka, and Anvil remain on the private pipeline network, and the frontend image has no pipeline secrets or runtime volumes. Stop Sentinel independently with `"${sentinel[@]}" stop sentinel`.

### Build and test

From `frontend/` with Node 26, run `npm ci`, `npm test`, and `npm run build`. The build runs the TypeScript check. `npm run dev` starts a local Vite server that proxies to the running FastAPI listener on port 8000.

From the repository root, with the Chromium and Playwright dependencies documented above, run:

```bash
python -m tests.browse_phase61
```

This checks live data, all routes and direct URLs, chart controls, clipboard interaction, polling, API failure and recovery, loading and empty states, and desktop and mobile layouts. It saves screenshots to the Git-excluded `data/frontend/phase6.1/` directory. The tests do not launch simulations.

The Phase 6.1 acceptance run displayed 64 canonical transactions and predictions, 29 active alerts, and 18 confirmed proofs. Before-and-after checks matched the persisted transaction, prediction, and proof rows and the frozen model checksum. All 12 local services were healthy.
