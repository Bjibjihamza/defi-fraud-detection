# Local deployment on Anvil

This guide installs the complete stack on one machine: local chain, streaming pipeline, model, audit worker, API and web application. Nothing leaves the machine except image and package downloads.

> The commands were assembled from the steps that built the reference deployment and checked against the code. A complete installation on a second machine has not been rehearsed.

## Requirements

- Linux or WSL 2, Bash, Git and Python 3 on the host.
- Docker with Compose. Verified with Docker 29.9.2 and Compose 5.6.1.
- [Foundry](https://getfoundry.sh/) 1.11.0, for `forge`.
- Free local ports 3000, 8000 and 8501. They are bound to 127.0.0.1.

The project was developed on Ubuntu 22.04 under WSL 2 with 6 cores and 7 GB of memory. File and image names contain the word `phase` for historical reasons; the services depend on these names.

Run every command from the repository root, in one Bash session.

## 1. Configure and deploy the contracts

```bash
if [ ! -e .env ]; then
  (
    umask 077
    local_db_password=$(python3 -c 'import secrets; print(secrets.token_hex(24))') || exit
    sed "s/^POSTGRES_PASSWORD=$/POSTGRES_PASSWORD=$local_db_password/" .env.example > .env
  )
fi
mkdir -p data/evidence data/ml/phase6.6
export LOCAL_UID=$(id -u) LOCAL_GID=$(id -g)

bash blockchain/script/install-deps.sh
forge build --root blockchain
forge test --root blockchain

phase2=(docker compose -f docker-compose.yml -f infrastructure/compose.phase2.yml \
  --profile local --profile phase2)
"${phase2[@]}" build simulator
"${phase2[@]}" run --rm simulator blockchain.script.deploy_local --deployment-id phase2-reference
```

`.env` receives a generated database password. `install-deps.sh` checks out pinned commits of OpenZeppelin Contracts and forge-std. The deployment creates test accounts and DUSD, and writes addresses and ABIs to `data/deployments/phase2-reference.json`, the ID that the services expect. To use another ID, set `STREAM_DEPLOYMENT`.

## 2. Regenerate the model

The model is not published. These commands rebuild the frozen artifact from fixed seeds, without network access:

```bash
docker build -f infrastructure/ml.Dockerfile -t defi-fraud-ml:phase4-study .
study=(docker run --rm --network none --user "$(id -u):$(id -g)" \
  -v "$PWD/data/ml:/workspace/data/ml" defi-fraud-ml:phase4-study)
root=data/ml/phase4-study

"${study[@]}" machine_learning.generate_dataset --seed 202604 --output data/ml/phase4-dataset
"${study[@]}" machine_learning.study_dataset --output "$root/data" --split supervised
"${study[@]}" machine_learning.study_dataset --output "$root/data" --split validation
"${study[@]}" machine_learning.study fit --original data/ml/phase4-dataset \
  --data "$root/data" --output "$root/frozen"
sha256sum "$root/frozen/model.joblib"
```

Expected checksum:

```text
9e5d68c1c375c2cb2af2f763937d4e6df53acf4601a4d4610d4d4474ac4d4520
```

The ML worker refuses any other file. Regeneration was byte-identical on the reference machine; other processor architectures were not tested. If the checksum differs, do not change the expected value to continue: the published results would no longer describe your model.

Each command needs a fresh output directory, so a retained artifact is never overwritten.

## 3. Start the stack

```bash
sentinel=(docker compose -f docker-compose.yml -f infrastructure/compose.phase3.yml \
  -f infrastructure/compose.phase5.yml -f infrastructure/compose.phase6.yml \
  -f infrastructure/compose.phase6.1.yml \
  --profile local --profile phase3 --profile phase5 --profile phase6 --profile phase61)
"${sentinel[@]}" build stream-init phase5-init api dashboard sentinel
"${sentinel[@]}" up -d --wait --wait-timeout 180 \
  collector session-producer enricher ml-worker audit-worker simulation-runner dashboard sentinel
"${sentinel[@]}" ps
```

Define `sentinel` again in each new shell. Compose needs every overlay and profile.

| Address | Service |
|---|---|
| <http://127.0.0.1:3000> | DeFi Sentinel |
| <http://127.0.0.1:8000/docs> | API documentation |
| <http://127.0.0.1:8501> | Streamlit, the historical interface |

## 4. Create activity

A new chain is empty. Submit operations in the Transaction Lab, or run a reproducible campaign of 32 local transactions:

```bash
"${phase2[@]}" run --rm simulator simulator.generator \
  --deployment-id phase2-reference --run-id first-campaign --seed 42 --count 4
```

Use a new run ID each time. `--scenarios S1 S5` selects a subset. The seed reproduces the actions and block intervals; transaction hashes depend on the run. Then follow the [demonstration guide](../development/demo-guide.md).

## Build the ML report

The Machine Learning workspace needs an offline report. Without it the rest of the application works, and its routes answer 503. The report also requires the original experiment, the test split and a snapshot of 43 enriched events, so run at least two campaigns first.

<details>
<summary>Phase 4 commands: full study and report</summary>

```bash
mkdir -p data/ml/phase4-live
docker compose exec -T kafka /opt/kafka/bin/kafka-console-consumer.sh \
  --bootstrap-server kafka:9092 --topic transactions.enriched \
  --partition 0 --offset earliest --max-messages 43 --timeout-ms 15000 \
  > data/ml/phase4-live/enriched.jsonl

"${study[@]}" machine_learning.train --seed 731 --dataset data/ml/phase4-dataset \
  --output data/ml/phase4-model
"${study[@]}" machine_learning.evaluate --artifact data/ml/phase4-model/model.joblib \
  --dataset data/ml/phase4-dataset --output data/ml/phase4-evaluation
"${study[@]}" machine_learning.study_dataset --output "$root/data" --split test \
  --frozen "$root/frozen"
"${study[@]}" machine_learning.study test --data "$root/data" --frozen "$root/frozen" \
  --output "$root/results"
"${study[@]}" machine_learning.study_diagnostics --original data/ml/phase4-dataset \
  --original-model data/ml/phase4-model/model.joblib --data "$root/data" \
  --frozen "$root/frozen" --live data/ml/phase4-live/enriched.jsonl --output "$root/diagnostics"

machine_learning/build_report.sh
```

</details>

The builder checks checksums, scores the test splits again and stops without writing if a recorded metric differs. Two checks compare files that these commands do not create; they appear as “not available”, never as passed. Run `machine_learning/build_report.sh` again to explain newer events. A failed build keeps the previous report.

## Operate

```bash
"${sentinel[@]}" stop                                   # pause; all data is kept
"${sentinel[@]}" up -d --no-deps --wait <service>        # restart one service
"${sentinel[@]}" logs --tail=100 <service>
```

- Workers resume from stored offsets and checkpoints.
- Anvil saves its state every 30 seconds and on graceful shutdown.
- `down --volumes` deletes the chain, the topics and the database. Use it only to start again from nothing. Contracts and simulations must then be created again.
- There is no scheduled PostgreSQL backup.
- After changing a Compose file, run `python3 infrastructure/describe_deployment.py`.

| Symptom | Check |
|---|---|
| A bind mount is reported missing | Steps 1 and 2 create `data/deployments`, `data/simulations/.anvil.lock`, `data/evidence` and the model directory |
| The ML worker restarts | Compare the checksum of the model with step 2 |
| Campaign sessions are not collected | The run needs a `campaign.json` that names the configured deployment |
| The ML workspace says “report unavailable” | Build the report |
| “Explanation unavailable” | The event is newer than the report |

## Settings

| Variable | Default | Purpose |
|---|---|---|
| `STREAM_DEPLOYMENT` | `phase2-reference` | Deployment manifest to follow |
| `STREAM_SCHEMA`, `STREAM_TOPIC_PREFIX` | `defi_stream`, empty | Isolate a second stream on the same servers; the prefix ends in a dot |
| `CHAIN_CONFIRMATIONS` | 0 | Extra blocks before an event is collected |
| `JOIN_WAIT_SECONDS` | 5 | How long an event waits for its session |
| `AUDIT_CONFIRMATIONS` | 0 | Extra blocks before a proof is confirmed |
| `AUDIT_RETRY_SECONDS` | 2 | Pause between anchoring attempts |
