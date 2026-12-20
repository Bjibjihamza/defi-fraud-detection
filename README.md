# DeFi fraud detection

Academic prototype for real-time fraud detection in DeFi transactions, with machine learning and on-chain audit proofs. The technical specification, `Cahier_des_charges_technique_Groupe4.pdf`, is local project documentation under `docs/`. This repository covers Phases 1 and 2.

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
