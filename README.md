# DeFi fraud detection

Academic prototype for real-time fraud detection in DeFi transactions, with machine learning and on-chain audit proofs. The technical specification, `Cahier_des_charges_technique_Groupe4.pdf`, is local project documentation under `docs/`. The stack covers local infrastructure, DeFi simulation, streaming enrichment, anomaly detection, on-chain proofs and the DeFi Sentinel web application. To present it, start with the [demonstration guide](#demonstration-guide).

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

FastAPI reads the current chain, enrichment, scoring and audit records from PostgreSQL. It checks the live AuditRegistry for evidence verification and queries Kafka for consumer lag. Streamlit renders the API responses in five views. Overview tracks canonical activity and infrastructure. Transactions exposes filters, event revisions and feature snapshots. Risk Alerts displays experimental anomaly scores and the applicable thresholds. Blockchain Audit shows anchor records and verifies uploaded evidence. Simulation launches predefined campaigns and polls for receipts, predictions and alerts.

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

Phase 6.1 introduced Live Overview and six workspace routes. Phase 6.2 implements the DeFi Transaction Lab. The other five workspaces retain their development states. Streamlit continues to provide the Phase 6 workflows.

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

Open [DeFi Sentinel](http://127.0.0.1:3000) or [Streamlit](http://127.0.0.1:8501). Nginx serves the React app and proxies monitoring and Lab routes under `/api/` on the same origin. The monitoring network connects Nginx to FastAPI. PostgreSQL, Kafka, and Anvil remain on the private pipeline network, and the frontend image has no pipeline secrets or runtime volumes. Stop Sentinel independently with `"${sentinel[@]}" stop sentinel`.

### Build and test

From `frontend/` with Node 26, run `npm ci`, `npm test`, and `npm run build`. The build runs the TypeScript check. `npm run dev` starts a local Vite server that proxies to the running FastAPI listener on port 8000.

From the repository root, with the Chromium and Playwright dependencies documented above, run:

```bash
python -m tests.browse_phase61
```

This checks live data, all routes and direct URLs, chart controls, clipboard interaction, polling, API failure and recovery, loading and empty states, and desktop and mobile layouts. It saves screenshots to the Git-excluded `data/frontend/phase6.1/` directory. The tests do not launch simulations.

The Phase 6.1 acceptance run displayed 64 canonical transactions and predictions, 29 active alerts, and 18 confirmed proofs. Before-and-after checks matched the persisted transaction, prediction, and proof rows and the frozen model checksum. All 12 local services were healthy.

## Phase 6.2 — Interactive DeFi Transaction Lab

Open [DeFi Transaction Lab](http://127.0.0.1:3000/transaction-lab). Wallet Explorer reads DUSD balances, test ETH balances, and current loan debt directly from local Anvil. Wallet history uses canonical transactions already persisted by the stream. Addresses in the deployment manifest are separated into signing wallets, receive-only wallets, and deployed contracts.

Manual payments, loan issuance, and partial or full repayment use the deployed DeFiPlatform contract. The API queues validated jobs in PostgreSQL. The existing runner executes them asynchronously through the configured unlocked test accounts on chain 31337. It checks the selected wallet, balance, allowance, loan ownership, remaining debt, and pool limit or liquidity as applicable. A shared queue and Anvil lock serialize writes with the existing simulation dashboard and coordinate submission with the audit worker. Test accounts and RPC stay server-side.

### Start or upgrade the local stack

With the Phase 6 services and the live deployment running, use the `sentinel` Compose array above from the repository root.

```bash
"${sentinel[@]}" build api sentinel
"${sentinel[@]}" run --rm --no-deps phase6-init
"${sentinel[@]}" up -d --no-deps --wait api simulation-runner sentinel
"${sentinel[@]}" ps
```

The initializer applies the additive `004_transaction_lab.sql` migration. These commands preserve the existing PostgreSQL, Kafka, and Anvil volumes. Streamlit remains available at [http://127.0.0.1:8501](http://127.0.0.1:8501).

### Lab API

Use the API directly at [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs) or through the Sentinel same-origin `/api` prefix. Responses use `schema_version: 1`. Token raw units, ETH wei, and loan IDs are strings. Display amounts use the token's live decimals.

| Method and route | Request and result |
|---|---|
| `GET /lab/wallets` | Configured wallets, exact live balances and allowances, deployment contracts, block height, token decimals, lending pool balance and loan limit. |
| `GET /lab/wallets/{address}` | Current active loan principal and outstanding debt, plus paginated canonical transaction history. History uses `limit` (1–30) and `offset`. |
| `POST /lab/runs` | Accepts a manual operation or campaign. Requires an `Idempotency-Key` UUID header. Returns HTTP 202 and the run location. |
| `GET /lab/runs` | Recent Lab jobs with `limit` (1–30) and `offset`. |
| `GET /lab/runs/{run_id}` | Job status and counts, per-step results, actual stage timestamps, transaction and block references, prediction thresholds, alert ID and proof details. |

A manual request uses `kind: "manual"`, `operation: "PAYMENT"`, `"LOAN_ISSUED"`, or `"LOAN_REPAID"`, a configured `actor`, and a decimal-string `amount` such as `"2.625"`. Provide `recipient` for payments and `loan_id` for repayments.

A campaign uses `kind: "campaign"`, `scenarios` (distinct codes S1–S6), `count` (1–8 per scenario), `seed` (0–2,147,483,647), `pace_percent` (50–200) and `delay_ms` (0–500). Maximum campaign size is 32 transactions. S3 and S6 require a count of at least two, S4 requires three, and each S5 loan cycle uses three transactions. The interval percentage scales the simulated on-chain spacing. Wall delay controls the time between submissions. Reusing a seed can reuse the S4 recipient addresses. Observed scores vary with chain history and the frozen model.

An identical retry returns the existing run. A conflicting key or concurrent job returns 409. The Lab accepts at most one new job every two seconds and returns 429 when rate limited. The browser must use a configured localhost origin for writes. Invalid request fields return 422. A worker-side precondition failure is shown as a failed execution, with no transaction hash when submission never occurred. The existing runner stops a campaign at its first failure and reports unattempted steps as skipped. Interrupted writes are not replayed automatically.

The tracker shows actual RPC receipt observations, collector outbox timestamps, session availability, enrichment and scoring records, and audit receipt confirmation. The block timestamp can differ from wall-clock time because the simulator controls block spacing. Late session records are retained, while the enrichment decision already persisted for that event remains fixed. Scenario labels stay in their separate evaluation files and are absent from the session, event and feature streams.

### Acceptance commands

The API integration command submits real transactions on the local test deployment. The separate revert test provisions a disposable chain. It uses the previously built simulator image and Foundry artifacts.

```bash
mkdir -p data/frontend/phase6.2
python3 -m tests.verify_phase62 --output data/frontend/phase6.2/api-acceptance.json
"${sentinel[@]}" cp data/frontend/phase6.2/api-acceptance.json api:/tmp/lab-acceptance.json
tests/verify_live.sh api verify_phase62_stream /tmp/lab-acceptance.json
bash tests/exercise_phase62_revert.sh
python -m tests.browse_phase62 --launch
```

`verify_phase62` also checks rejected input, wallet and loan preconditions, idempotent retries, and each new proof: evidence file hash, API verification, and a mismatch for a modified in-memory copy. The stream check decodes every `ProofAnchored` receipt and compares it with PostgreSQL and the registry entry.

The browser test uses the Playwright installation documented above. With `--launch` it drives a double-clicked payment, a rejected payment, a loan, partial and full repayments, and an S3/S6 campaign through the page controls, then writes `browser-acceptance.json`. Reconcile that file with the same stream command. Without `--launch` it inspects the latest S3/S6 campaign and saves screenshots without adding transactions. Run the suites one at a time because the Lab accepts a single active job, and run the revert test without other heavy jobs so that its disposable database starts in time.

### Observed acceptance (22 December 2026)

The final pass ran against the deployed build. Live totals across all acceptance runs:

| | Before | After |
|---|---:|---:|
| Transactions and predictions | 79 | 122 |
| Alerts | 36 | 62 |
| Confirmed proofs | 23 | 42 |

- The 43 new transactions came from one API run (13) and three browser runs (10 each). The first browser run submitted all operations and then stopped on an incorrect test assertion. The third repeated the flow after the mobile fix below.
- All 43 have correlated sessions. The API run and the last two browser runs also matched across receipts, the three Kafka topics and PostgreSQL.
- All 42 stored proofs matched their anchoring receipt, registry entry and evidence hash. The 19 new proofs verified through the API, and a modified copy of each returned `MISMATCH`.
- Nine submissions failed preconditions and never reached the chain. The disposable-chain test recorded a mined contract revert as `FAILED`.
- The page overflowed to 570 pixels on a 390-pixel viewport. Hidden status labels escaped the scrolling tables. This is fixed, and the test now compares against the fixed viewport width.

| Mean time from recorded submission | API run | Final browser run |
|---|---:|---:|
| Receipt observed | 22.08 ms (13) | 22.00 ms (10) |
| Prediction persisted | 723.59 ms (13) | 472.40 ms (10) |
| Proof confirmed, critical events | 1,083.54 ms (5) | 1,091.64 ms (4) |

These are worker observations on a shared development machine with local Anvil confirmation settings. Earlier development runs on 21 December raised the totals from 64 to 79. The first smoke payment of that day has missing session context because it lacked the producer's deployment marker, and its late session was retained.

**Repayment limitation:** all 32 live repayments are flagged, 25 as critical and 7 as elevated, including ordinary partial and full repayments. The training data contains no anomalous repayments and its repayment intervals differ from the live chain. These alerts reflect distribution shift and are not evidence of fraud. Their proofs show that the recorded score was not altered, not that the score is correct. The model and thresholds remain frozen.

## Phase 6.3 — Live Transaction Network

`/transaction-network` draws canonical DUSD movements as an interactive D3 force graph. It is read-only. Data comes from one endpoint, `GET /network`; the existing `/transactions` route was not enough because it has no score, alert or proof per event and returns at most 100 rows.

### Graph model

A **node** is a wallet or the `DeFiPlatform` contract, identified by its address. Names such as `actor-01` come from the deployment manifest. They are test labels, not verified identities, and other addresses stay unnamed.

An **edge** is one canonical event, identified by `chain_id:tx_hash:log_index`. Its direction follows the money:

| Event | Source | Destination | Contract evidence |
|---|---|---|---|
| `Payment` | Sender | Recipient | `safeTransferFrom(sender, recipient)` |
| `LoanIssued` | DeFiPlatform | Borrower | `safeTransfer(borrower)` from the pool |
| `LoanRepaid` | Borrower | DeFiPlatform | `safeTransferFrom(borrower, platform)` |

The wallet that sent the transaction is returned separately as `actor`. The ERC-20 `Transfer` log of the same call describes the same movement and is not counted again. Audit anchors and pool funding are not edges.

- **Severity** belongs to the exact event revision and block hash. An event without a score is pending, never normal. A replaced event does not inherit the former score or proof.
- **Aggregated mode** groups by source, destination and operation. Totals are exact integers. The edge takes the highest severity it contains, with no averaging, and is pending only when nothing is scored.
- **Edge width** (1.2–7 px) and **node radius** (13–32 px) use a square-root scale relative to the largest visible amount and operation count.
- **Colour** shows severity. **Line style** shows the operation: solid payment, dashed loan, dotted repayment. Edges always bend left of their direction, so opposite flows never overlap.

### API

`GET /network` accepts `limit` (1–1000, default 500), `window_seconds` or `start`/`end`, repeated `operation` and `severity` (including `PENDING`), `wallet` (address, address prefix or part of a label), `min_amount`, `max_amount`, `tx_hash` (or prefix) and `run_id`. All filters combine. The response holds the newest matching events, their wallets with lifetime totals, recent runs, and `matched_events` with `truncated`.

- Block timestamps run ahead of wall-clock time on the local chain, so `window_seconds` ends at the latest event, not at the current time.
- Run filtering relies on recorded transaction hashes. Events from runs started on the command line have no run.

Aggregated relationships is the default mode. The page loads the newest 500 matching events and always states whether the result is complete or partial. It also explains that relative ranges count back from the latest indexed event. Switching modes keeps node positions and zoom.

The page polls every 5 seconds, one request at a time. Unchanged responses cause no work in the graph. Positions, zoom and selection survive refreshes, and only newly discovered wallets restart the simulation. Individual mode draws at most the newest 300 events; statistics, the list and aggregated mode cover every returned event.

### Verify

```bash
tests/verify_live.sh api verify_phase63             # graph against chain and database, read-only
tests/verify_live.sh audit-worker verify_integrity  # all records, Kafka and proofs, read-only
tests/verify_live.sh api test_live_guard            # the active database refuses test writes
python3 -m unittest tests.test_database_policy      # static check of every test file
tests/exercise_phase63_db.sh                 # retraction, replacement and pending states on a disposable copy
python -m tests.browse_phase63               # read-only; needs Playwright
python -m tests.browse_phase63 --launch      # submits three local transactions
```

### Observed acceptance (22 December 2026)

- All 125 edges match the platform logs, the token `Transfer` logs and the database rows for source, destination, amount, severity, alert and proof. There are no duplicates. Eight filter combinations match an independent scan.
- Three live operations added exactly three edges. They appeared 1.3–4.5 seconds after the event became canonical, which is the polling interval. Scores had arrived by then, so the pending state was tested only with intercepted responses and the disposable database.
- The endpoint took 95–224 ms for the full history. The first graph appeared after 0.7–1.8 seconds in headless Chromium.
- No reorganization has occurred on this chain. Retraction and replacement were tested on the disposable database and in the browser with intercepted responses.

### Database incident and safeguards

**Incident (22 December 2026).** A new integration test was meant to change temporary tables only. The service helper `database()` autocommits, so each `ON COMMIT DROP` table disappeared at once and later statements reached the real tables. One historical transaction and its enriched row were deleted, and three fields of another transaction were changed. The blockchain, Kafka, predictions, alerts, loans and proofs were not affected. A foreign key error exposed the problem within the same run.

**Recovery.** The original values came from Kafka, the stored prediction snapshots and the old row versions still on disk. The repair was rehearsed on a disposable copy, approved, and applied in one transaction that would have aborted on any mismatch. Afterwards `verify_integrity` matched all 125 events with the chain, both Kafka topics, the enriched features, the predictions, the alerts, the loan state in the contract and all 43 proofs. The 122 earlier events also match the report saved before the incident.

**Prevention.** Tests can open PostgreSQL only through `tests/database_access.py`:

- `disposable_database()` writes only to a server started with `cluster_name=sentinel-disposable`. PostgreSQL accepts this setting at server start only, so no client option or environment variable can make the active server pass. Anything else is refused before the first statement.
- `read_only_database()` is used for live checks. `tests/verify_live.sh` also forces read-only sessions from outside the module.
- `tests/test_database_policy.py` fails if a test file opens its own connection or writes without the disposable connection.
- The disposable suites start their own marked server.

These safeguards cover the project's tests. They do not restrict the services or a person with the database password.

### Limitations

- The endpoint evaluates its joined query over the full event table before applying `limit`. This is fast for hundreds of events but was not measured for large histories.
- Individual mode is dense when two wallets share dozens of events. Aggregated mode is clearer.
- Loans and repayments keep the known distribution shift: all 33 live repayments are flagged. Severity describes a model score, not a wallet.
- Live balances cover configured wallets and the lending pool only.

## Phase 6.4 — Investigation Center

`/investigation` searches every recorded event and explains how one event was scored. It is read-only: it submits no transaction and stores no analyst decision.

| URL | View |
|---|---|
| `/investigation` | All transactions, with filters, sorting and pages held in the URL |
| `/investigation?view=alerts` | Elevated and critical alerts |
| `/investigation/<event_id>?revision=<n>&section=<name>` | One event revision. Sections: overview, `features`, `history`, `audit`, `technical` |
| `/investigation/alerts/<alert_id>` | Redirects to the event revision that raised the alert |

An event is identified by `chain_id:tx_hash:log_index` and its revision, because one transaction can emit several events. Live Overview, the graph panels and completed Lab operations link here, and the back link returns to the originating page with its filters. An event links back to the graph with its transaction or wallet selected.

### API

- `GET /investigation/events` returns up to 100 rows per page. Sort by `time`, `amount`, `score`, `operation` or `detected`. It accepts the `/network` filters (without `window_seconds`) plus `alerts_only`, `min_score`, `max_score`, repeated `audit_status`, `alert_id` and `scope` (`canonical`, `historical`, `all`). Unscored events sort last and never match a score range.
- `GET /investigation/events/{event_id}?revision=` returns identity, prediction, stored inputs, lifecycle, alert, proof and earlier wallet history, using a fixed number of queries.
- `GET /investigation/events/{event_id}/execution?revision=` reads the receipt, decoded events and registry entry from Anvil. It is separate so that a chain outage does not hide database records.

The existing `/transactions` and `/alerts` routes are unchanged. They lack score, proof and run filters and sorting.

### What the page shows

- **Score.** The percentage of normal synthetic validation events of the same operation that had a lower raw model output. It is not a probability of fraud. The interface rounds scores down to one decimal, so 98.97 reads 98.9 and never contradicts its elevated severity. The validation counts come from the frozen model's `metadata.json`, mounted read-only, and are shown only when its version equals the version that scored the event.
- **Model inputs.** The 11 values stored with the prediction, unchanged. Zero, “No”, unavailable and unrecorded are shown differently. For unavailable numeric inputs, the frozen preprocessing uses the training median; only the two averages also have a missing-value indicator. Contributions to the raw model output are described in Phase 6.6.
- **Wallet history.** Only canonical events strictly before the selected position, as in the feature computation. Loans are rebuilt from earlier loan events. The page links separately to the current wallet state. A historical revision shows no history, because the chain before it may have changed.
- **Lifecycle.** Only recorded wall-clock times. Submission and receipt times exist only for Lab operations; other events show “Not recorded”. Block time is excluded because the simulator controls it.
- **Proof.** A confirmed proof shows that the evidence was not changed after anchoring. It does not show that the prediction is correct. The page links to the proof in Blockchain Audit, where the evidence can be verified.

### Verify

```bash
tests/verify_live.sh api verify_phase64   # every event, input, receipt and filter, read-only
tests/exercise_phase63_db.sh              # also runs test_phase64 on the disposable copy
python -m tests.browse_phase64            # read-only; needs Playwright; --only runs one part
```

The browser suite is sensitive to load. Run it when the machine is otherwise idle.

### Observed acceptance (22 December 2026)

- **Reconciliation.** All 125 events, 125 predictions (61 normal, 21 elevated, 43 critical), 64 alerts and 43 confirmed proofs match single-table reads. So do all 1,375 stored input values, every recorded lifecycle time and all 125 receipts. Ten sort orders, 15 filter combinations and two page sizes match an independent scan.
- **Point-in-time history.** For every event, `amount`, `avg_amount`, `new_recipient`, `active_loans` and `history_missing` were recomputed from the earlier events alone and equal the stored inputs.
- **Rare states.** One live payment was scored without its session, which arrived 94 seconds later; its page says so. Pending predictions, failed proofs, replaced and removed events, and missing receipts were tested on the disposable database or in the browser with changed responses.
- **Latency**, median (maximum) of 15 sequential requests inside the API container: list 37 ms (108 ms), alerts by score 39 ms (55 ms), detail 39 ms (67 ms), execution 64 ms (101 ms). In headless Chromium the first table appeared after 1.0 seconds and an investigation after 0.9 seconds.
- **Defects found and fixed.** Opening a historical revision returned an error. Two filter changes made in quick succession could restore a filter that had just been cleared; the graph page had the same fault. Clearing filters left invalid text in its box.

### Limitations

- All 33 live repayments are flagged, 26 critical and 7 elevated. The synthetic data has no anomalous repayments and live repayment timing differs, so these alerts reflect distribution shift. The page says this on every repayment.
- Of the 43 critical alerts, 17 are loan originations and 26 are repayments. No live payment has been scored critical.
- Command-line campaigns keep no run record, so their events cannot be found with the run filter.
- The list query evaluates the full joined history before paging. It was not measured beyond 125 events.
- No analyst decisions or per-event feature contributions.

## Phase 6.5 — Blockchain Audit and Integrity Lab

`/blockchain-audit` lets anyone check stored evidence against the digest anchored in `AuditRegistry`, and see what happens when a copy is changed. It is read-only: it submits no transaction and stores no upload or result.

| URL | View |
|---|---|
| `/blockchain-audit` | Stored totals, performance of confirmed anchors, and what a proof establishes |
| `/blockchain-audit/proofs` | All proofs, with filters, sorting and pages held in the URL |
| `/blockchain-audit/proofs/<alert_id>` | One proof: evidence, verification, original transaction, anchor transaction and lifecycle |
| `/blockchain-audit/lab?alert=<alert_id>` | Integrity Lab: change a copy of the evidence and verify it |

Live Overview, the graph, finished Lab operations and the Investigation Center link to the proof. The Streamlit verifier stays available until the final frontend acceptance.

### Verification

The page sends the exact bytes to `POST /proofs/{alert_id}/verify`, the Phase 5 verifier. The registry digest is read from the chain on every request.

| Result | Meaning |
|---|---|
| Verified | The SHA-256 of the bytes equals the anchored digest, and the alert and event identities match |
| Mismatch | The digest or an identity differs |
| Pending | The proof is still queued, or its anchor lacks the required confirmations |
| No proof on chain (`MISSING`) | The registry has no entry for this alert |
| Not verified (`UNAVAILABLE`, HTTP 503) | The registry could not be read, or its entry, log and receipt disagree |

“Anchor confirmed” is a stored processing state and is never shown as “Verified”. The browser also hashes the bytes itself and rejects an answer whose digest, alert or HTTP status does not fit.

The formatted and field views are for reading. Hashing, uploads and downloads use the original bytes. In the Integrity Lab, a field edit replaces only that value's characters. The bit grid, Hamming distance and changed fields are calculated in the browser from the two actual byte sequences.

### API

- `GET /audit/summary` returns stored counts, gas, timing statistics and up to 500 samples. Only confirmed anchors are measured.
- `GET /audit/proofs` returns up to 100 rows per page. Sort by `requested`, `confirmed`, `score`, `operation`, `block` or `gas`. Filter by prefix with `alert_id`, `tx_hash`, `anchor_tx_hash` and `digest`, or by `operation`, `state`, `start`, `end` and `scope`.
- `GET /audit/proofs/{alert_id}` returns the stored record. `/chain` reads the registry entry and receipt from Anvil, separately, so a chain outage does not hide the record.
- `GET /audit/proofs/{alert_id}/evidence` returns the stored bytes as an attachment.

Evidence access takes only an alert ID that has a proof record. The file name is derived from that ID; links, special files and files over 64 KiB are refused. The API mounts only `data/evidence`, read-only. Nginx allows these routes by exact pattern and refuses verification bodies over 72 KiB; the API refuses anything over 64 KiB.

### Measurement boundaries

Results describe one local Anvil node, not public Ethereum.

- **Alert to confirmed proof:** stored alert time to stored confirmation time.
- **Anchor submission to receipt:** recorded just before sending, until the worker stored the receipt. This is only the last part of the alert-to-proof time.
- **Lifecycle:** the worker requests the anchor before it prepares the evidence. The digest is stored with the evidence and has no time of its own, so it shows “Not recorded”.

### Verify

```bash
tests/verify_live.sh api verify_phase65   # all proofs, tampering and access limits, read-only
tests/exercise_phase63_db.sh              # also runs test_phase65 on the disposable copy
python -m tests.browse_phase65            # read-only; needs Playwright; --only runs one part
```

### Observed acceptance (22 December 2026)

- **Reconciliation.** For all 43 proofs, the file bytes, SHA-256, PostgreSQL record, registry entry, `ProofAnchored` log, anchor receipt, alert and event revision agree, and the verifier returns `VERIFIED`.
- **Tampering.** On one loan origination and one repayment, the original and the restored bytes were `VERIFIED`. One digit, a text field, an added space, a removed line break, reserialized JSON, malformed JSON and binary data were each `MISMATCH`. The distances were 107 to 145 of 256 bits and equal an independent calculation.
- **Performance** (n = 43). Gas 94,355 to 94,391, total 4,058,609. Alert to confirmed proof: mean 604 ms, median 427 ms, maximum 2.05 s. Anchor submission to receipt: mean 257 ms, median 243 ms, maximum 855 ms.
- **Security.** Ten traversal and unknown-identifier requests exposed no file through the API or the proxy. Oversized, empty and wrongly typed uploads were refused, and an uploaded script was shown only as text. Chain height, issuer nonce, six database tables and all evidence files were unchanged afterwards.
- **Simulated states.** Pending, failed, conflicting, orphaned, historical and missing proofs, and an unavailable registry, do not occur in the live data. They were tested on the disposable database or with changed responses in the browser.
- **Latency**, median (maximum) of 15 sequential requests inside the API container, on a busy machine (load average 9.6 on 6 cores): summary 102 ms (261 ms), list 126 ms (260 ms), detail 42 ms (76 ms), evidence 37 ms (94 ms), chain 75 ms (268 ms), verify 64 ms (235 ms).

### Limitations

- The registry shows that evidence is unchanged since anchoring. It does not show that the evidence was right when written, that the prediction was correct, or that fraud occurred.
- One operator runs the chain, the issuer and the database, so the anchor has no independent guarantee.
- The verifier reads the registry through the same API. For a check without it, use `python -m audit.verifier` as in Phase 5.
- No live payment has a proof, because none has been scored critical.
- The Integrity Lab does not edit files that contain carriage returns or invalid UTF-8, because a text box would change them. It still verifies them.
- The Integrity Lab's list shows the newest 100 confirmed proofs. Older ones open from the proof page.
- The list query joins the full history before paging. It was not measured beyond 43 proofs.

## Phase 6.6 — Machine Learning and Data Quality

`/ml-data-quality` documents how the frozen model was built, how it performed on synthetic test data, and how live data differs. It is read-only: it trains nothing, changes no threshold and stores nothing.

| URL | View |
|---|---|
| `/ml-data-quality` | Method, frozen model, preprocessing, calibration and the reason for selection |
| `/ml-data-quality/evaluation` | Four candidates on the same test split, confusion matrix, PR and ROC curves, scores by class, threshold exploration, and the original experiment shown separately |
| `/ml-data-quality/data-quality` | Datasets, checks with denominators and sources, missing values, leakage controls, timeliness, and the 11 inputs with their distributions |
| `/ml-data-quality/shift` | Live events against normal synthetic validation events of the same operation, and the repayment limitation |
| `/ml-data-quality/explainability` | Permutation importance, impurity importance, and exact contributions for one event |

The Investigation Center links to these pages and shows the contributions of the selected event under “Model inputs”.

### Report and live measurements

Static results come from two files in `data/ml/phase6.6/`, built offline. `report.json` holds aggregates. `explanations.json` holds the contributions for each live prediction stored at build time.

The builder checks the frozen checksums, reads the six datasets, scores the test splits again with the unchanged models, and stops without writing if a checksum, a count or a recorded metric differs. Phase 4 did not keep the raw test scores, so the curves come from this second scoring. It must reproduce every value in `results/metrics.json`.

Each check says whether it was executed for the report, executed live, or is a recorded Phase 4 result. Only the point-in-time recomputation of the 37,000 synthetic feature vectors is recorded; it was not repeated.

### Build the report on a fresh installation

The report is optional for the rest of the application. Without it the API starts normally, the ML report routes answer HTTP 503 and their pages say that the report is unavailable. Live quality checks still work.

1. Run the Phase 4 commands under [Generate, train and evaluate](#generate-train-and-evaluate), [the 43-record snapshot](#score-a-live-record-snapshot-without-joining-the-streaming-consumer-group) and [Phase 4 improvement study](#phase-4-improvement-study). They create `phase4-dataset`, `phase4-model`, `phase4-evaluation`, `phase4-live` and `phase4-study/{data,frozen,results,diagnostics}` under `data/ml/`. The snapshot step uses `--max-messages 43`; it ends after 15 seconds if fewer records exist. `phase4-model` and `phase4-study/frozen` are also what the ML worker and API need to start.
2. Start PostgreSQL and the Phase 5 and 6 services, so that the `predictions` table exists. It may be empty.
3. Build the report. The running API uses it on the next request.

```bash
machine_learning/build_report.sh   # 1 to 2 minutes; reads data/ml and PostgreSQL, fits nothing
```

The last line prints the build time and the number of event explanations. Two checks compare files that these commands do not create (a second generation of all files, and a checksum list of the original experiment). On a fresh installation they are listed as “not available” and never as passed.

Repeat step 3 to explain newer events. A failed build leaves the previous report in place. The script stops if PostgreSQL cannot be read, rather than writing a report without explanations.

### Report integrity

The API reads the files on every request and reuses a parsed result only for identical bytes. File time and size are not used, because both can stay the same when a file is replaced. A report is refused with HTTP 503 when any of these fail:

- its own SHA-256, and the SHA-256 of the mounted model metadata;
- agreement with the frozen model: version, features, parameters, thresholds, calibration, and the checksums of the training and validation files;
- agreement with itself: each rate follows from its confusion counts, and the threshold sweep matches the counts at 95 and 99;
- the expected structure of every section;
- for explanations, the SHA-256 recorded in the report.

After an error the pages drop earlier report results instead of showing them. Responses carry `Cache-Control: no-store`. The checksums detect damage and mix-ups. They are not signatures: someone who can write to `data/ml` could build a consistent false report. `test_phase66_ml` detects that by scoring the test split itself.

### API

All routes accept only GET. No route takes a file path or returns a dataset record.

| Route | Content |
|---|---|
| `/ml/model`, `/ml/datasets`, `/ml/explainability` | Report sections with build time and checksum |
| `/ml/evaluation?scope=` | Results for `ALL` or one operation |
| `/ml/features?name=` | Histograms and quantiles of one input, by split, operation and class |
| `/ml/explanations/{event_id}` | Contributions, or `NOT_COMPUTED` unless the stored inputs, score, revision and model match exactly |
| `/ml/coverage` | Build time, and how many current predictions have an explanation |
| `/ml/quality`, `/ml/shift` | Measured from PostgreSQL on each request, in a read-only snapshot. Only `/ml/quality` works without the report |

### Methods

- **Difference between live and synthetic inputs.** The largest gap between the two cumulative distributions over shared bins, from 0 to 1. For yes or no inputs, the difference in the share of “Yes”. No significance is claimed.
- **Permutation importance.** Mean loss of average precision over five shuffles of one input on the test split. Impurity importance comes from the training data and answers a different question.
- **Contributions.** Exact Shapley values, described below.

### Event explanations

- **Explained output.** The raw Random Forest output `predict_proba[:, 1]`: the mean over 300 trees of the class-weighted share of anomalous training events in the leaf that the event reaches. It is not a probability of fraud. The 0–100 score is a later ranking of this output, so contributions do not add up to the score.
- **Background population.** All normal events of the revised validation split (seed 81037) with the same operation: 1,735 payments, 273 loan originations and 870 repayments. These are the same events that calibrate the score. The baseline is their mean raw output: 0.477, 0.550 and 0.010. The operation type is equal in the event and the background, so it always contributes zero.
- **Method.** Interventional Shapley values, computed exactly and without sampling. For a set *S* of inputs, *v(S)* is the mean output when the inputs in *S* come from the event and the others from each background event in turn. The contribution of an input is its average gain in *v* over all orders of adding the inputs. For one event, one background event and one leaf, let *a* be the number of inputs for which only the event satisfies the path, and *b* the number for which only the background event does. If the path can be satisfied at all, the leaf value is added to each of the first group with weight (*a*−1)! *b*! / (*a*+*b*)! and subtracted from each of the second with weight *a*! (*b*−1)! / (*a*+*b*)!. `machine_learning/explain.py` sums this over all leaves, trees and background events.
- **Preprocessing.** The fitted preprocessing of the frozen pipeline is applied first. Scaled values, missing-value indicators and one-hot columns count as the original input they come from, so there are 11 contributions for 15 model columns.
- **Validation.** The result was compared with the definition, evaluated by calling the model for all 2¹¹ = 2,048 input sets. On a small random forest with missing values and eight background events, the two agree to 10⁻¹². On the frozen forest, with one live event of each operation and six background events, the largest difference was 5.3 × 10⁻¹⁶. With the full background, baseline plus contributions equals the raw output for all 125 live predictions, with a largest difference of 1.9 × 10⁻¹⁵. The full background was not checked by brute force.
- **Coverage.** The Explainability page and `/ml/coverage` show when the explanations were built, how many current predictions they cover, and when the first uncovered one was scored. An event is covered only if its stored inputs, score, revision and model version are exactly those explained. Every other event shows “Explanation unavailable”.

### Verify

```bash
tests/verify_live.sh api verify_phase66   # API against plain SQL and files, read-only
tests/exercise_phase66_fresh.sh           # fresh copy, disposable database, about 2 minutes
python -m tests.browse_phase66            # read-only; needs Playwright; --only runs one part
docker run --rm --network none -v "$PWD:/src:ro" -w /src -e PYTHONDONTWRITEBYTECODE=1 \
  --entrypoint python defi-fraud-ml:phase4-study -m unittest tests.test_phase66_ml
docker run --rm --network none -v "$PWD:/src:ro" -w /src -e PYTHONDONTWRITEBYTECODE=1 \
  --entrypoint python defi-fraud-monitoring:phase6 -m unittest tests.test_phase66
```

`test_phase66_ml` scores the test split itself and derives the confusion counts, average precision, ROC area and every curve point without the report's code. It also contains both brute-force comparisons. `exercise_phase66_fresh.sh` copies the repository files and the retained Phase 4 outputs, and checks the API before the build, after it, and with a damaged report. It does not repeat the Phase 4 training.

### Observed acceptance (23 December 2026)

- **Metrics.** All reported values were reproduced. Random Forest, elevated: precision 70.96%, recall 32.12%, F1 0.442, false positive rate 4.62% (TN 4,235, FP 205, FN 1,059, TP 501). Critical: 85.76%, 18.14%, 0.299 and 1.06% (4,393, 47, 1,277, 283). Average precision 0.588, ROC area 0.749.
- **Data.** 37,000 scored events in six splits match their manifests. No two splits share an event, wallet, contract, session or campaign seed. 46 regenerated files are byte-identical to the originals.
- **Live records.** For 125 of 125 events, the features equal a recomputation from earlier events, and the frozen model reproduces the stored score. One event had no session context in time.
- **Explanations.** 125 of 125 live predictions, with a largest additivity error of 1.9 × 10⁻¹⁵.
- **Repayments.** 33 live repayments: 26 critical, 7 elevated, none normal. The median time since the previous operation is 60 s live and 450 s in the reference; the differences are 0.94 for this input and 0.96 for the number of operations in the last minute. A repayment is critical above a raw output of only 0.092, against 0.832 for a payment.
- **Reference medians.** Phase 4 reported 526 s and this page reports 450 s. Both are correct medians of `time_since_last_tx`, for different synthetic splits. 526 s covers the 1,335 repayments of the revised **test** split. 450 s covers the 870 repayments of the revised **validation** split, which this page uses because it calibrates the score. All repayments in both splits are normal. The other splits range from 486 s (original training) to 615 s (original test), so 60 s live is far below all of them.
- **Fresh installation.** Without a report, 8 core routes answered normally and 7 report routes answered 503. The build then worked from the documented files alone, and the running API used the new report without a restart.
- **Latency** through Nginx, median (maximum) of 12 sequential requests on a busy machine: static routes 4 to 8 ms (17 ms), shift 43 ms (53 ms), quality 113 ms (195 ms).

### Limitations

- All performance results describe synthetic data. Live events have no reliable labels, so live accuracy, precision, recall and false positive rate cannot be measured.
- No dataset contains an anomalous repayment. Recall for repayments has never been measured.
- The live sample is small, and events of one wallet depend on each other. A difference may explain alerts, but does not prove that they are wrong.
- No training event lacked `time_since_last_tx`, so the model has no missing-value indicator for it. It treats a wallet's first live operation as if the gap were the training median of 197 s.
- The contributions replace inputs independently, so some compared combinations may not occur in practice. Events scored after the last report build have no explanation.
- The fresh-installation rehearsal used copies of the retained Phase 4 outputs and a copy of the live database. It did not repeat the training or start a new chain.
- The curves show up to 300 of the distinct scores per model. Average precision and ROC area use all of them.
- Unavailable, damaged and empty states do not occur in the live data. They were tested with temporary files and changed browser responses.

## Phase 6.7 — Infrastructure Digital Twin

`/infrastructure` draws the real deployment and shows what each service last reported. It is read-only: it cannot start, stop or change anything, and it has no access to Docker.

| URL | View |
|---|---|
| `/infrastructure` | Topology graph, details of the selected component or connection, and observed activity. `?focus=` and `?trace=` keep a selection |
| `/infrastructure/streaming` | Broker, topics, offsets, consumer groups and lag |
| `/infrastructure/performance` | The nine recorded stages, the three paths after a prediction, and recorded durations |
| `/infrastructure/deployment` | Networks, volumes, local addresses, contracts, images and one-time jobs |

### Topology

- **Containers.** Images, networks, ports, mounts and health check settings come from the Compose files. `python3 infrastructure/describe_deployment.py` writes them to `backend/deployment.json`, without commands or environment variables. Run it again after changing a Compose file; `--check` fails if the file is outdated.
- **Connections.** Compose cannot tell what the code does, so the 25 connections are declared in `backend/topology.py`, each with the file that implements it. A test checks that the file exists and that both containers share a network.
- **Nodes.** 12 containers have solid cards. Four Kafka topics, two contracts and two folders are dashed, because they are not services. The three one-time jobs and the simulator tool are listed under Deployment and have no health state.
- **Arrows** follow the data. Two heads mean a request and its answer. A line shows a connection that the code uses, not traffic. Health probes are not drawn.
- **Upstream and downstream** follow one-way connections only. Following two-way database access would connect every service with every other.

The graph has fixed positions and no simulation. A new state changes colors and texts only, so nothing moves and dragged nodes stay in place until “Reset layout”.

### Service states

The API cannot see the result of Docker's own health checks, and the page says so. It observes each service in a way that it can check itself:

| Service | Observation |
|---|---|
| Anvil | RPC answer on chain 31337, and the recorded contracts exist |
| Kafka | Broker metadata, and every pipeline topic has a leader |
| PostgreSQL | Read-only queries succeed |
| Six workers | Process liveness only: the database lock that each one holds while it runs, and the age of its last statement. For the three consumers also the state of their consumer group |
| Sentinel, Streamlit | Their HTTP health page |
| API | It answered |

- **For a worker, “Healthy” means that its process runs and queries the database.** It does not prove complete health: a worker could hold its lock and still reject or delay messages. Waiting work, failed proofs, rejected messages and lag are shown separately for that reason.
- **Healthy** needs a successful observation. **Degraded** means that a service answers but something it needs is missing. **Unavailable** means that the check failed or no process holds the lock. **Unknown** means that the check itself was impossible, for example for workers while PostgreSQL is down.
- **Stale** means a worker without a statement for 45 seconds, the limit that the Docker checks also use. If the page receives no answer for 20 seconds, every service becomes stale, also when updates are paused.
- “Last healthy” is known only since the API started.

### Observations and activity

The page asks every 5 seconds, never twice at the same time, and stops when it is paused, hidden or closed. The API runs its five checks in parallel. A check that fails or hangs affects only its own values, ends after 6 seconds and is not started twice. Several viewers share one result for 2 seconds.

A part of the graph lights up for about two seconds only if a stored count or the latest block increased between two answers. There are no simulated packets.

An offset is a position in a partition, not a number of messages. Lag is the end offset minus the committed offset. Both are read from broker metadata: nothing is consumed, committed or created.

### Durations

All durations compare two stored times of the clock that every container shares. Block timestamps are controlled by the simulator and are not used. P95 needs at least 20 samples. Values from 23 December 2026, over the whole recorded history:

| Duration | From → to | Samples | Median | P95 | Maximum |
|---|---|---:|---:|---:|---:|
| Transaction confirmation | Submitted → receipt received | 61 | 8 ms | 107 ms | 134 ms |
| Event collection | Receipt received → event stored | 61 | 135 ms | 265 ms | 560 ms |
| Delivery to the enricher | Event stored → received by the enricher | 125 | 234 ms | 32.3 s | 32.9 s |
| Correlation and features | Received → features stored | 125 | 101 ms | 310 ms | 5.07 s |
| Delivery to a prediction | Features stored → prediction stored | 82 | 84 ms | 334 ms | 1.20 s |
| Model inference | Model called → returned | 125 | 38 ms | 104 ms | 845 ms |
| Alert to confirmed proof | Alert stored → proof confirmed | 43 | 427 ms | 1.46 s | 2.05 s |
| Anchor confirmation | Anchor submitted → receipt received | 43 | 243 ms | 407 ms | 855 ms |
| Submission to prediction | Submitted → prediction stored | 61 | 492 ms | 760 ms | 5.48 s |
| Submission to confirmed proof | Submitted → proof confirmed | 25 | 920 ms | 1.44 s | 1.69 s |

The 32-second values belong to events that were waiting when the pipeline was first started. “Delivery to a prediction” leaves out events enriched before the ML worker was deployed. Submission times exist only for Lab transactions.

### API

All routes accept only GET and answer with `Cache-Control: no-store`.

| Route | Content |
|---|---|
| `/infrastructure/topology` | Nodes, connections, configured containers, networks and contracts |
| `/infrastructure/status` | One result per check, service states, chain, Kafka, database and stages |
| `/infrastructure/performance` | Durations with their exact boundaries, and anchoring gas |

### Verify

```bash
tests/verify_live.sh api verify_phase67   # API against SQL, Kafka metadata, RPC and model files
python3 -m tests.reconcile_phase67        # API against docker inspect, the Kafka tools and psql
tests/exercise_phase63_db.sh              # waiting and failed work, on a disposable copy
python -m tests.browse_phase67            # read-only; needs Playwright; --only runs one part
docker run --rm --network none -v "$PWD:/src:ro" -w /src -e PYTHONDONTWRITEBYTECODE=1 \
  --entrypoint python defi-fraud-monitoring:phase6 -m unittest tests.test_phase67
```

### Observed acceptance (23 December 2026)

- **Deployment.** All 12 running containers match the page in image name, networks, ports, mounts and health. None is privileged or mounts the Docker socket.
- **Telemetry.** Kafka offsets and lag equal the output of the Kafka tools: 125, 125, 125 and 43, with lag 0 in all three groups. Record counts equal `psql`. Block, contracts, checkpoint, thresholds and four recomputed durations agree with their sources.
- **Unchanged.** The checks left 125 transactions, 125 predictions, 64 alerts, 43 proofs, all evidence files, the frozen model and all consumer offsets as they were. No transaction was submitted.
- **Latency** of a new status result through Nginx: median 199 ms, maximum 308 ms, in 6 requests on a busy machine.

### Limitations

- Docker health, restarts, logs, and the use of CPU, memory, disk and network are not available to the API and are not shown.
- The page shows the configured image. A container can still run an earlier build of the same tag. Only `reconcile_phase67` can see it. See the table below.
- Only Anvil and PostgreSQL report a version. The Kafka image also creates two unnamed volumes that Compose does not list.
- Counts describe stored records since the first event. They are not counters of the running process, and command-line campaigns are missing from “Blockchain execution”.
- Outages, degraded and stale states, and new activity did not occur during acceptance. They were tested with isolated fixtures, the disposable database and changed browser responses. No live service was stopped.

### Older containers

On 23 December 2026 two containers ran an earlier build of their image tag. Their files and Python packages were compared with the current images:

| Service | Tag | Running image | Current image | Difference |
|---|---|---|---|---|
| `dashboard` | `defi-fraud-dashboard:phase6` | `481f05d11a29` | `175ebe3c66dd` | None: every application file and package is identical |
| `simulation-runner` | `defi-fraud-monitoring:phase6` | `25500a2277cc` | Changes with every API build | Only the API routes of later phases, which the runner does not import. Its own code and all packages are identical |

Rebuilding them is not necessary, because it would not change their behaviour. The next normal `up -d` for these services replaces them with the current image.

## Phase 6.8 — Integrated application and demonstration

The seven workspaces now work as one application. This phase added no service, API route, table or dependency. It connected the pages, corrected wording that claimed too much, and tested complete journeys. The only server change is one PostgreSQL setting, described under [Lab run latency](#lab-run-latency).

To present the project, go to the [demonstration guide](#demonstration-guide).

### Dashboard architecture

The browser talks only to Nginx on port 3000. Nginx serves the React build and passes an allowlist of paths to FastAPI. FastAPI reads PostgreSQL, the chain, Kafka metadata, the evidence folder and the ML report. Its only writes are queued Lab and simulation jobs, which the `simulation-runner` executes.

| Workspace | Path | Question it answers | Continues to |
|---|---|---|---|
| Live Overview | `/` | What is happening now? | Every other workspace |
| DeFi Transaction Lab | `/transaction-lab` | What happens when I submit an operation? | Graph, investigation, proof |
| Live Transaction Network | `/transaction-network` | Who paid whom? | Investigation, proof, Lab run, Lab form for a wallet |
| Investigation Center | `/investigation` | Why does this event have this score? | Graph, proof, Integrity Lab, explanation, shift, Lab run |
| Blockchain Audit | `/blockchain-audit` | Is the stored evidence still the anchored evidence? | Investigation, graph |
| Machine Learning & Data Quality | `/ml-data-quality` | How good is the model, and where does live data differ? | Investigation |
| Infrastructure Monitoring | `/infrastructure` | Which services run, and is work waiting? | The workspace of the selected component |

- **One identity.** Links carry the event ID and revision, the alert ID, or the run and transaction. They are built in `frontend/src/lib/navigation.ts` and nowhere else.
- **Way back.** Every “Back” link returns to the previous workspace with its filters, also after several steps.
- **Wallet → Lab** selects the wallet and operation in the form. It never submits.
- **Two transactions.** The original DeFi operation and the audit anchor always have separate labels.

### Terms on the pages

| Label | Meaning |
|---|---|
| Reachable (Overview) | The dependency answered the API. This is not Docker health. |
| Healthy (Infrastructure) | A check of that service succeeded recently. |
| Anchor confirmed | The anchoring transaction was mined and recorded. The evidence was not checked by this label. |
| Verified | The exact bytes were hashed now and equal the digest in `AuditRegistry`. |
| Normal, Elevated, Critical | Experimental score below 95, from 95, from 99. Not proof of fraud. |

### Demonstration guide

About 7 minutes. Start the stack, open <http://127.0.0.1:3000>, and check that the Overview shows “Dependencies reachable”. Step 2 submits real transactions on the local chain, which stay in the history. Without them, use the recorded examples below.

| # | Time | Do this | Say this |
|---|---:|---|---|
| 1 | 45 s | **Live Overview.** Point at the counts, the score distribution and the infrastructure panel. | On-chain events and off-chain sessions are joined, scored by a frozen model, and critical alerts are anchored on the chain. |
| 2 | 60 s | **DeFi Transaction Lab.** In “Manual operation”, choose Payment, `actor-02`, `recipient-01`, 12.5 and submit. Optionally issue a loan of 60. | These are real transactions through the Solidity contract. Submission takes about 5 seconds to start. |
| 3 | 45 s | Stay in **Execution tracker**. | Receipt, event, session, 11 inputs, prediction, alert and proof, each with its stored time. |
| 4 | 45 s | Click **Show in graph**. Clear the filters to see all wallets. | The arrow follows the money. Color is severity, line style is the operation. |
| 5 | 60 s | Click **Investigate transaction**, then **Model inputs**. | These are the exact stored inputs. For recorded examples, contributions are shown too. The score is an indicator, not a verdict. |
| 6 | 45 s | Open recorded example B, then **Alert and proof** → **Verify evidence in Blockchain Audit** → **Verify original**. | The operation and the anchor are two transactions. The digest is read from the chain. |
| 7 | 60 s | Click **Try to tamper with a copy** → **Change one amount digit** → **Verify modified copy**, then **Restore original** and verify again. | One digit changes about half of the 256 bits. Only a browser copy changes; nothing is stored. |
| 8 | 60 s | **Machine Learning & Data Quality** → **Evaluation**, then **Distribution shift** → **Loans repaid**. | Synthetic recall is only 32.12% and 18.14%. Every live repayment is flagged, because live timing differs from the training data. |
| 9 | 45 s | **Infrastructure Monitoring.** Select “ML inference”, then open **Streaming**. | The graph shows declared connections and stored progress. It has no Docker access and no controls. |

**Recorded examples.** Paste a hash into “Transaction hash” in the Investigation Center, then click **Investigate**.

| | Operation | Score | Transaction |
|---|---|---|---|
| A | Payment, 3.25 DUSD, block 261 | Normal | `0xb1acf7295884be7c6992c47bd9d75094d5b302c151e59e2cad2485533ac3b149` |
| B | Loan issued, 184 DUSD, block 258, anchor in block 260 | 100.0 Critical | `0x48b3307fd7a1132a489ebf8a096275b64e86abe0226023a71f9e5418b94024fe` |
| C | Loan repaid, 12.5 DUSD, block 263, anchor in block 264 | Critical (known shift) | `0x421dbe599e452beef08f02af74e8a03dbc8e2c45d3ecf314e597fba23d3211d8` |

**If something fails**

- *The Lab is slow or the submission fails.* Do not submit again: open the run under “Recent runs”. If it does not finish, continue with example B. Its recorded steps are at “Open in the Lab” in the graph.
- *The new payment is normal.* That is expected, and it has no proof. Continue with example B. Never raise amounts to force an alert.
- *“Explanation unavailable”.* Explanations are built offline. New events have none until the report is rebuilt. Use example B.
- *A page shows “Unavailable”.* Open Infrastructure Monitoring to see which check failed. All other steps still work on stored records.
- *These hashes exist only in this deployment.* On a new installation, run a small Lab campaign first and pick examples from the Investigation Center.

### Verify

```bash
python -m tests.browse_phase68                    # all journeys, read-only; --only runs one part
python3 -m tests.reconcile_phase68 record FILE    # fingerprint of every row, file, offset and check
python3 -m tests.reconcile_phase68 compare BEFORE AFTER --demo data/frontend/phase6.8/demo.json
tests/verify_live.sh audit-worker verify_phase68 TX_HASH    # one transaction through every stage
tests/verify_live.sh ml-worker verify_phase68 --rescore     # stored scores against the frozen model
```

`python -m tests.browse_phase68 --launch` submits three real transactions. Run it only on purpose.

### Observed acceptance (23 December 2026)

**Three new operations**, submitted once through the page by `actor-02`:

| | Payment | Loan issued | Loan repaid |
|---|---|---|---|
| Amount | 12.5 DUSD | 60 DUSD, loan 37 | 20 DUSD, 40 remaining |
| Transaction | `0x44af7397…d4689a` | `0xafacdb4a…1225c5` | `0xbda71688…0b12c5` |
| Block, gas | 265, 44,731 | 266, 118,794 | 268, 54,337 |
| Score | 1.2 Normal | 99.6 Critical | 100.0 Critical |
| Evidence digest | None | `0x0cd77c32…fb08b6` | `0x4902aed0…3d8e8c` |
| Anchor | None | Block 267, verified | Block 269, verified |

Time after submission:

| Stage | Payment | Loan issued | Loan repaid |
|---|---:|---:|---:|
| Receipt received | 109 ms | 12 ms | 12 ms |
| Event stored | 264 ms | 219 ms | 226 ms |
| Session joined | 477 ms | 373 ms | 490 ms |
| Features stored | 565 ms | 394 ms | 514 ms |
| Prediction stored | 1,243 ms | 787 ms | 646 ms |
| Proof confirmed | — | 1,882 ms | 1,537 ms |

Before submission, each job waited 4.6 to 5.2 seconds for the runner and its preparation. These are three single samples on a busy machine, not a benchmark.

Both critical results came from the unchanged model. The wallet already had 15 active loans, and repayments are affected by the known shift. They do not show that the operations were fraudulent.

**Before and after**

| Record | Before | After |
|---|---:|---:|
| Transactions, enriched events, predictions | 125 | 128 |
| Normal / elevated / critical | 61 / 21 / 43 | 62 / 21 / 45 |
| Alerts | 64 | 66 |
| Confirmed proofs | 43 | 45 |
| Loans, Lab and dashboard runs | 36, 46 | 37, 49 |
| Evidence files | 44 | 46 |
| Offsets: on-chain, off-chain, enriched, critical | 125, 125, 125, 43 | 128, 128, 128, 45 |
| Consumer lag, unsent outbox rows | 0, 0 | 0, 0 |
| Healthy containers | 12 of 12 | 12 of 12 |

All 1,542 earlier rows in 14 tables, including the rows repaired in Phase 6.3, and all 44 earlier evidence files are identical. Model and report files kept their SHA-256. The frozen model reproduces all 128 stored scores.

**Integrity Lab**, example B: 878 bytes with digest `0xc1bb0186…dac1ee5`. One changed digit gave `0xe671a13f…c10cf`, 122 of 256 different bits and `MISMATCH`. The restored bytes were `VERIFIED`. No record changed and no transaction was sent.

**Tests**

| Check | Result |
|---|---|
| Frontend: types, build, 42 unit tests | Passed |
| `test_phase62`, `test_phase66`, `test_phase67`, `test_database_policy` | 2, 10, 16 and 4 tests passed |
| Disposable PostgreSQL: `exercise_phase63_db.sh` | 32 tests passed |
| Live, read-only: database guard, `verify_phase63` to `verify_phase67`, `verify_phase62_stream`, `verify_integrity`, `reconcile_phase67` | Passed |
| Browser suites 6.1 to 6.8, without `--launch` | Passed |
| Browser suite 6 (Streamlit) | Passed in 4 of 5 runs. One run timed out opening a dropdown |

Two older browser tests changed. Suite 6.3 now waits until the layout is at rest instead of a fixed 3 seconds. Suite 6.6 now accepts alerts that are newer than the report, and checks that their explanation is shown as unavailable.

Not rerun, because their code did not change: Foundry contract tests, `test_phase3`, `test_phase4`, `test_phase5`, `test_phase66_ml`, the disposable-chain revert test, the fresh-installation rehearsal, and every older suite that submits transactions.

### Lab run latency

One browser run received a 503 for a Lab run. PostgreSQL overestimated the cost of the query and compiled it (JIT), which took hundreds of milliseconds for a few milliseconds of work. On a busy machine it passed the 3-second limit. The API now turns JIT off for its read-only snapshots. The response time fell from 179–490 ms (12 requests) to 35–71 ms (10 requests).

### Limitations

- **Repayments:** all 34 live repayments are flagged, 27 critical and 7 elevated. No live payment has been scored critical.
- **Explanations** cover the 125 events of the last report build, not the three new ones.
- **Example hashes** in the guide belong to this deployment.
- **“Back”** history lives in the browser tab. A link opened in a new tab offers the default destination.
- **Screenshots** of whole pages cut the fixed side bar at the window height. The page itself does not.
- The limitations of each earlier phase still apply.

### Remaining work

- **Phase 7, public testnet.** Done, see [Phase 7](#phase-7--ethereum-sepolia).
- **Phase 8, final validation.** A complete run on a fresh machine from the README alone, a decision on removing the Streamlit dashboard, and the final report.
- **Model.** Labelled, realistic repayment data would be needed before repayment scores mean anything. The model stays frozen until then.

## Phase 7 — Ethereum Sepolia

The same contracts and pipeline also run on the public test network Ethereum Sepolia (chain 11155111). Local Anvil stays the default. Test ETH has no value, and the code refuses every other public network, including mainnet.

### Isolation and keys

- `infrastructure/compose.sepolia.yml` is a separate Compose project, `defi-sepolia`. It has its own Kafka, PostgreSQL volume (schema `defi_sepolia`), networks and image, and publishes no port. Its files are in `data/sepolia/`, which Git ignores.
- `CHAIN_NETWORK=sepolia` selects the network in `simulator/local_chain.py`. Without it, everything uses Anvil.
- Two test keys are in `secrets/sepolia/`, which Git ignores. The audit worker can read only `audit.key`. Only the manual `operator` service reads both.
- The default RPC is public and needs no account. Set `SEPOLIA_RPC_URL` in `.env` to use another one.
- Events and proofs need two further blocks. Model, thresholds and features are the same frozen files.

### Deploy

```bash
sepolia=(docker compose --project-directory . -f infrastructure/compose.sepolia.yml)
mkdir -p data/sepolia secrets/sepolia
"${sepolia[@]}" build init          # needs the Foundry artifacts in blockchain/out
docker run --rm --network none -u "$(id -u):$(id -g)" -v "$PWD/blockchain/script:/workspace/blockchain/script:ro" \
  -v "$PWD/secrets:/workspace/secrets" defi-fraud-sepolia:local blockchain.script.sepolia wallets
```

Request free Sepolia ETH for the `simulator` address, for example from the [Google Cloud faucet](https://cloud.google.com/application/web3/faucet/ethereum/sepolia). Setup needs about 0.004. Never send real ETH.

```bash
"${sepolia[@]}" run --rm --no-deps operator check     # balances and cost, sends nothing
"${sepolia[@]}" run --rm --no-deps operator deploy    # broadcasts 9 transactions, about 5 minutes
"${sepolia[@]}" up -d
"${sepolia[@]}" run --rm --no-deps operator demo      # broadcasts 3 transactions, once
"${sepolia[@]}" stop                                  # keeps all data
```

`deploy` and `demo` refuse to run a second time. Verify saved evidence against the public chain, here through a second RPC provider:

```bash
SEPOLIA_RPC_URL=https://sepolia.drpc.org "${sepolia[@]}" run --rm --no-deps init \
  audit.verifier data/evidence/f280f72599832e93c4ca93ed28126b23b373d7e80ddeb4c23c912a58fee0dfe2.json --confirmations 2
```

### Deployment of 23 December 2026

| Contract | Address |
|---|---|
| DemoToken | [`0x72050406fa1dF7EE7b56cA1FBea103aE172a4864`](https://sepolia.etherscan.io/address/0x72050406fa1dF7EE7b56cA1FBea103aE172a4864) |
| DeFiPlatform | [`0x5EA040988dC76652d0068c60E4c7c6A52dF179Fe`](https://sepolia.etherscan.io/address/0x5EA040988dC76652d0068c60E4c7c6A52dF179Fe) |
| AuditRegistry | [`0xD2A8D9398e53DddF8D2c43D81eE0B91f462571bc`](https://sepolia.etherscan.io/address/0xD2A8D9398e53DddF8D2c43D81eE0B91f462571bc) |

All 13 transactions succeeded. They used 16,435,484 gas and cost 0.00164 test ETH.

| # | Step | Transaction | Block | Gas |
|---:|---|---|---:|---:|
| 1 | Fund the audit wallet | [`0x2aa45f3b…6131ce`](https://sepolia.etherscan.io/tx/0x2aa45f3bd9b9fdd103a67737af7e1ef3b1cec2412b7dbc275ec1c442276131ce) | 12397596 | 204,600 |
| 2 | Deploy DemoToken | [`0x2727d985…5b6d9c`](https://sepolia.etherscan.io/tx/0x2727d985433977a92467ac9a521e578e63c1d573d708e1ba4ae8c2c5165b6d9c) | 12397598 | 5,089,701 |
| 3 | Deploy DeFiPlatform | [`0xfd584a46…b2eab0`](https://sepolia.etherscan.io/tx/0xfd584a461fd8450bf2691532cc6087733e8faf35b43f0c9c848fb35388b2eab0) | 12397600 | 6,270,410 |
| 4 | Deploy AuditRegistry | [`0x1b3bb3da…ed1732`](https://sepolia.etherscan.io/tx/0x1b3bb3dacabc88215aff2a7d4b3e79849f0ed203b33d486d2372dd18f1ed1732) | 12397602 | 3,023,027 |
| 5 | Mint pool DUSD | [`0x7466ef5b…bfbda2`](https://sepolia.etherscan.io/tx/0x7466ef5bb9f1f44946f2580b96d41abb3d94477c3937734530162be14fbfbda2) | 12397604 | 240,908 |
| 6 | Approve pool DUSD | [`0xc4ec9189…c1631b`](https://sepolia.etherscan.io/tx/0xc4ec91894ec8b8d6dfe118e89283711019a997027fd23ad7f4c9f8b697c1631b) | 12397606 | 128,340 |
| 7 | Fund the loan pool | [`0xb2d7b2a0…58c124`](https://sepolia.etherscan.io/tx/0xb2d7b2a09baccc6d5af509a9b36bcd4f5fbb7e70df5dcc118eb32249ee58c124) | 12397608 | 137,655 |
| 8 | Mint wallet DUSD | [`0x50e8c7f9…573a3f`](https://sepolia.etherscan.io/tx/0x50e8c7f99e0c0aafd5d68a0d9b1e633f381ed4ff7240528b54ac93666a573a3f) | 12397610 | 142,988 |
| 9 | Approve the platform | [`0x674429ea…a8fb47`](https://sepolia.etherscan.io/tx/0x674429ea8003853bcb82c420e23d56ea59d83598afa1acc33902d1dd6da8fb47) | 12397612 | 128,628 |
| 10 | Payment, 12.5 DUSD | [`0xee6a1b55…b33a40`](https://sepolia.etherscan.io/tx/0xee6a1b555c04a3d251e9ce9b945b7f27f19b7775083d70fc38669893b4b33a40) | 12397616 | 151,451 |
| 11 | Loan issued, 60 DUSD | [`0xfd9d3621…9bd685`](https://sepolia.etherscan.io/tx/0xfd9d3621b63d83cf302f0d0190f68991c6a4dabae660c9a339de82da6d9bd685) | 12397618 | 398,654 |
| 12 | Loan repaid, 60 DUSD | [`0xe33ec7e4…75c3db`](https://sepolia.etherscan.io/tx/0xe33ec7e4c331553dd30dca310a8d15092d5d59a5975daca58e3c7e5ca375c3db) | 12397620 | 166,871 |
| 13 | Anchor the proof | [`0x59163332…a2ad70`](https://sepolia.etherscan.io/tx/0x591633328fce9e7cc26c2bf2f1e78db75f8ad88e23d9da32727a9f1de4a2ad70) | 12397623 | 352,251 |

### Detection and proof

| Operation | Score | Severity |
|---|---:|---|
| Payment | 49.1 | Normal |
| Loan issued | 85.3 | Normal |
| Loan repaid | 100.0 | Critical |

- **Alert** `0xf280f72599832e93c4ca93ed28126b23b373d7e80ddeb4c23c912a58fee0dfe2`, the only one.
- **Digest** `0x7768b05fb7d501ca2fdd29ccf0a9c14430f4115bf002b5151dbb95389e0ac2f3`, anchored in block 12397623. The proof was confirmed 37 seconds after the alert reached the audit worker, including two further blocks.
- **Verification** through another RPC provider than the one used for anchoring: `VERIFIED`. A copy with one changed digit: `MISMATCH`. `cast call getProof` returns the same digest without project code.
- **Trace.** `verify_phase68` matched receipt, Solidity event, Kafka records, session, features, score, alert and proof for all three operations.

The critical alert is genuine output of the unchanged model, but it is not evidence of fraud. It is the [known repayment limitation](#limitations-5): the model flags live repayments routinely.

### Limitations

- The demonstration has three operations. The CDC mentions several dozen as a target volume for Sepolia; its acceptance criterion (one payment, one loan cycle, one alert proof) is met.
- DeFi Sentinel shows only the local chain. Use the explorer links for Sepolia.
- The contract source is not verified on the explorers, so they show event data as raw hexadecimal values.
- Sepolia needs about 3.4 times more gas than local Anvil. The audit worker therefore estimates its gas limit there.
- The payment recipient is the audit wallet, so that only two wallets are needed.
- No chain reorganization occurred. Public RPC providers may limit requests or stop their service.
- Screenshots, receipts and evidence are in `data/sepolia/` on the machine that ran the deployment, not in the repository.
