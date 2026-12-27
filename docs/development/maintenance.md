# Maintenance and tests

Rules that keep the retained deployment, the model and the published results valid.

## Invariants

### Data and evidence

- Never reset Docker volumes or delete transactions, predictions, alerts, proofs or evidence of a retained deployment. Tampering demonstrations work on copies.
- Evidence is hashed, uploaded and downloaded as exact bytes. Do not parse and serialize it again first.
- Only `audit/verifier.py` decides a verification result. A stored `CONFIRMED` status is not a verification.
- The API reads evidence only by the alert ID of an existing proof, through a read-only mount. `data/evidence` also holds test reports, which must stay unreachable.
- Never commit `.env`, `secrets/` or anything under `data/`.

### Blockchain

- Never publish blockchain events directly to Kafka. Every event comes from a deployed contract.
- Contract addresses come from the deployment manifest in `data/deployments/`. Do not hardcode them.
- Anvil is the default network and `CHAIN_NETWORK` selects another. Do not add mainnet or mix the two stacks.
- Anything that broadcasts to Sepolia needs a deliberate decision: `operator deploy`, `operator demo`, and any critical alert there.
- The simulator, the simulation runner and the audit worker share `data/simulations/.anvil.lock`.

### Model

- Do not retrain or replace `random_forest-v2-2d1e66f40d4c`, or change the thresholds 95 and 99, without a new evaluation. The worker enforces the SHA-256.
- Ground-truth labels stay out of streams, features and API responses.
- Never compute accuracy, precision or recall for live events. Keep the original and revised experiments apart, and compare live inputs within one operation.
- Shapley contributions explain the raw forest output. Show them only for the exact stored inputs, score and model.
- The ML report comes from `machine_learning/build_report.sh`. Do not edit it by hand or weaken a builder check. Cache it by content, never by time or size.

### Presentation

- Never fabricate data, scores, progress or telemetry. Show an unavailable value as unavailable, not as zero.
- Do not label a wallet fraudulent. Scores are experimental indicators.
- Overview says “reachable”, Infrastructure says “healthy”, proofs say “Anchor confirmed”. Only a new check may say “Verified”.
- Do not derive latency from block timestamps. The simulator controls them.
- Wallet history uses only canonical events strictly before the selected one.
- Network edges follow the money. `Transfer` logs and audit anchors are not edges.

## Making a change

| Change | Also do |
|---|---|
| Database | Add a new migration; never edit an applied one. List it in the image's `.dockerignore` |
| API route | Add it to `infrastructure/sentinel.nginx.conf` and to the proxy in `frontend/vite.config.ts`; both are allowlists |
| Compose file | Run `python3 infrastructure/describe_deployment.py` |
| Service or connection | Add it to `backend/topology.py` and to both layouts in `frontend/src/features/infrastructure/layout.ts` |
| Link between workspaces | Use `frontend/src/lib/navigation.ts` and its `useUrlParams`, so that “Back” links keep working |
| API read | Use `store.snapshot()`: read-only, 3-second limit, JIT off. JIT compilation caused timeouts |
| Infrastructure view | No Docker access and no controls. Read Kafka metadata only; never consume, commit or create a group |

- Keep the word `phase` in Compose files, images, tests and consumer groups. Renaming a consumer group would lose its offsets.
- Reuse existing modules and avoid new dependencies.
- Restart only the affected services: `up -d --no-deps --wait <service>`.
- Worker images can be older than the source of `simulator/local_chain.py` and `audit/verifier.py`. Compare behaviour before rebuilding.

## Tests

### Without a live deployment

```bash
forge test --root blockchain
(cd frontend && npm ci && npm test && npm run build)     # Node 22.12 or newer; the image uses 26
python3 -m unittest tests.test_database_policy

docker run --rm --network none -v "$PWD:/src:ro" -w /src -e PYTHONDONTWRITEBYTECODE=1 \
  --entrypoint python defi-fraud-monitoring:phase6 -m unittest tests.test_phase62
```

| Test module | Image |
|---|---|
| `test_phase3` | `defi-fraud-streaming:phase3` |
| `test_phase4` | `defi-fraud-ml:phase4` |
| `test_phase5` | `defi-fraud-phase5:local` |
| `test_phase62`, `test_phase66`, `test_phase67` | `defi-fraud-monitoring:phase6` |
| `test_phase66_ml` | `defi-fraud-ml:phase4-study` |
| `test_phase6`, `test_phase63`, `test_phase64`, `test_phase65`, `test_phase67_db` | `tests/exercise_phase63_db.sh`, on a disposable PostgreSQL copy |

`test_phase4` and `test_phase66_ml` use the ML image, built from `infrastructure/ml.Dockerfile`. `test_phase66_ml` also needs the study files under `data/ml`.

### Disposable environments

| Script | Purpose |
|---|---|
| `tests/exercise_phase5.sh` | Failure, retry, duplicate, restart and rollback of audit transactions |
| `tests/exercise_phase62_revert.sh` | A mined contract revert. Run it without other heavy jobs |
| `tests/exercise_phase63_db.sh` | Database suites, retraction and pending states |
| `tests/exercise_phase66_fresh.sh` | Application with a missing, valid and damaged ML report |

### Read-only checks of a live deployment

```bash
tests/verify_live.sh audit-worker verify_integrity     # every record, topic and proof
tests/verify_live.sh api verify_phase63                # also verify_phase64 to verify_phase67
python3 -m tests.reconcile_phase67                     # API against Docker, Kafka and psql
python3 -m tests.reconcile_phase68 record FILE         # fingerprints of rows, files and offsets
```

Record fingerprints before any planned live submission, and compare them afterwards.

### Checks that submit transactions

These write permanent records to the local chain:

- `verify_phase6 --launch`, `verify_phase62`
- `browse_phase6`, `browse_phase62`, `browse_phase63` and `browse_phase68` with `--launch`
- every POST to `/simulations` or `/lab/runs`

### Browser suites

`python -m tests.browse_phase61` to `browse_phase68` need Playwright 1.66.1 and Chromium in a separate virtual environment. Run one suite at a time, because the Lab accepts a single active job. They fail under heavy CPU load, so check `uptime` before treating a timeout as a regression.

### Database access in tests

Tests open PostgreSQL only through `tests/database_access.py`: `disposable_database()` for writes, `read_only_database()` for live checks. Never bypass it or mark the active server as disposable. `ingestion.runtime.database()` is writable and commits automatically; using it in a test once [damaged live records](history.md#database-incident-and-safeguards).

## Accepting a change

1. Run the focused tests, then the regressions that the change can affect.
2. Check the running application.
3. Record measured results in [Evaluation](../results/evaluation.md), with their conditions and limits.
4. State separately what is implemented, tested, independently verified and unavailable.
