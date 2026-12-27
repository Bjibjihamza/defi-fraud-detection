# DeFi Sentinel

Local, real-time DeFi anomaly detection with on-chain audit proofs (academic project, public repository).
[README.md](README.md) is the detailed reference for every phase: commands, record formats, API tables and measured results. Read the relevant section instead of the whole file.

## Data flow

Simulator or Lab → `DeFiPlatform` on Anvil (chain 31337) → collector → Kafka `transactions.onchain`
Session files in `data/simulations/<run>/sessions.jsonl` → session producer → `transactions.offchain`
Both → enricher (11 features) → `transactions.enriched` → ML worker → `alerts.critical` → audit worker → evidence file + `AuditRegistry`

- PostgreSQL (schema `defi_stream`) holds all operational state and the outbox. FastAPI reads it; Nginx serves React and proxies `/api/`.
- API writes only enqueue jobs. `simulation-runner` executes one at a time, sharing `.anvil.lock` with the simulator and audit worker.
- Delivery is at least once, so consumers deduplicate. Event ID: `chain_id:tx_hash:log_index`, plus a `revision` for reorgs.
- The session producer ignores a run directory without a `campaign.json` naming the configured deployment ID.

## Where things are

| Path | Contents |
|---|---|
| `blockchain/` | Solidity contracts, Foundry tests, `script/deploy_local.py`, `script/sepolia.py` (wallets, check, deploy, demo) |
| `simulator/` | Scenarios S1–S6, campaign generator, `local_chain.py` (RPC, manifest, lock) |
| `ingestion/`, `processing/` | Collector, producer, schemas, enricher, `feature_engineering.py`, inference worker |
| `machine_learning/` | Dataset generation, comparative study, `predict.py`; `report.py` and `explain.py` build the dashboard report |
| `audit/` | Evidence encoding, anchoring, verifier |
| `backend/` | FastAPI: `api.py`, `store.py`, `simulations.py`, `network.py` (graph), `investigation.py`, `audit_explorer.py` (proofs, evidence bytes), `ml_quality.py` (evaluation report, live quality and shift), `topology.py` (declared connections) and `infrastructure.py` (service states, durations); Transaction Lab: `lab_*.py` |
| `frontend/src/` | React app: `routes.ts`, `features/overview`, `features/lab`, `features/network` (D3 in `graph.ts`, pure logic in `model.ts`), `features/investigation`, `features/audit` (byte and digest logic in `integrity.ts`), `features/ml` (charts in `charts.tsx`, pure logic in `model.ts`), `features/infrastructure` (positions and routes in `layout.ts`, D3 in `graph.ts`), shared `components/` (`Monitor`, `SortableTable`, `Lifecycle`), `lib/navigation.ts` (all links between workspaces) |
| `dashboard/` | Legacy Streamlit; keep it until its replacement is accepted |
| `database/migrations/` | Additive SQL, applied by the init services |
| `infrastructure/` | Compose overlays per phase, Dockerfiles, Nginx config, `describe_deployment.py` |
| `data/` (ignored) | Deployment manifest, runs, evidence, ML artifacts, acceptance output |

Contract addresses come from `data/deployments/phase2-reference.json`; never hardcode them.

## Commands

Compose needs every overlay and profile. Define this in each shell, from the repository root:

```bash
sentinel=(docker compose -f docker-compose.yml -f infrastructure/compose.phase3.yml \
  -f infrastructure/compose.phase5.yml -f infrastructure/compose.phase6.yml \
  -f infrastructure/compose.phase6.1.yml \
  --profile local --profile phase3 --profile phase5 --profile phase6 --profile phase61)
```

- UI <http://127.0.0.1:3000>, API docs <http://127.0.0.1:8000/docs>, Streamlit <http://127.0.0.1:8501>.
- Contracts: `forge test --root blockchain`.
- Frontend needs Node ≥ 22.12 (images use 26; the host default may be older): `npm ci && npm test && npm run build` in `frontend/`.
- The host `.venv` has no project dependencies. Run Python tests in the matching image with the source mounted read-only:

```bash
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
| `test_phase6`, `test_phase63`, `test_phase64`, `test_phase65`, `test_phase67_db` | Need PostgreSQL: run `tests/exercise_phase63_db.sh`, which uses a disposable copy. The active server refuses them. |
| `test_database_policy` | Host Python: `python3 -m unittest tests.test_database_policy` |

**These submit real transactions to the persistent local chain, so ask first:** `verify_phase6 --launch`, `verify_phase62`, `browse_phase6 --launch`, `browse_phase62 --launch`, `browse_phase63 --launch`, `browse_phase68 --launch`, and any POST to `/simulations` or `/lab/runs`. `exercise_phase62_revert.sh` uses a disposable chain; run it without other heavy jobs.

Browser tests need Playwright 1.66.1 in a throwaway virtual environment, not the host Python. Run live suites one at a time: the Lab accepts a single active job. In mobile checks compare `scrollWidth` with the fixed viewport width, because `innerWidth` grows with overflow.

## Rules

- Do not commit, push, or start a later phase without explicit authorization.
- Never reset Docker volumes, run destructive Git commands, or delete transactions, predictions, alerts, proofs or evidence. Tampering demos work on copies.
- Do not retrain or replace the frozen model `random_forest-v2-2d1e66f40d4c` or change its thresholds (elevated 95, critical 99). The ML worker enforces its SHA-256.
- Never fabricate data, scores, progress or telemetry. Show unavailable values as unavailable, not zero.
- Never publish blockchain events directly to Kafka. Writes go through the deployed contracts, configured test wallets and chain 31337, or Sepolia as below.
- Sepolia (chain 11155111) is a separate Compose project, `infrastructure/compose.sepolia.yml`, with data in `data/sepolia` and keys in `secrets/sepolia`. Anvil is the default; `CHAIN_NETWORK` selects the network. Never add mainnet, mix the two stacks, or broadcast (`operator deploy`, `operator demo`, or any critical alert there) without approval. Commands and addresses: README, Phase 7.
- Keep signing and RPC access server-side, and ports bound to 127.0.0.1.
- Never print or commit secrets, `.env`, or anything under `data/`.
- Token amounts, wei and loan IDs are integers internally and decimal strings in JSON. Timestamps are UTC.
- Ground-truth labels stay out of streams, features and API responses.
- Scores are experimental anomaly indicators, not proof of fraud. Do not label a wallet fraudulent from one transaction.
- Tests open PostgreSQL only through `tests/database_access.py`: `disposable_database()` for writes, `read_only_database()` for live checks. Never bypass it, pipe a test into a live container, or mark the active server as disposable. `ingestion.runtime.database()` is writable and autocommits; misusing it once damaged live history (README, Phase 6.3).
- `tests/exercise_phase66_fresh.sh` rehearses a fresh installation in a temporary Compose project with a disposable database.
- Run live checks with `tests/verify_live.sh <service> <module>`; `audit-worker verify_integrity` checks every record and proof.
- Investigation history uses only canonical events strictly before the selected one. Keep it that way, and keep unrecorded times unrecorded.
- Evidence is hashed, uploaded and downloaded as exact bytes. Never parse and reserialize it first. Only `audit/verifier.py` decides a verification result, and a stored `CONFIRMED` status is not one.
- The API reads evidence only by the alert ID of an existing proof, through a read-only mount of `data/evidence`. That folder also holds old test reports, which must stay unreachable.
- The API serves ML results only from `data/ml/phase6.6`, built by `machine_learning/build_report.sh`. The report is optional: without a valid one only its routes answer 503. Cache by file content, never by time or size. Never edit the report by hand or weaken a builder check to make it pass.
- Never compute accuracy, precision or recall for live events. Keep the original and revised experiments apart, and compare live inputs within one operation.
- Shapley contributions explain the raw forest output, not the 0–100 score. Show them only for the exact stored inputs, score and model.
- After changing a Compose file run `python3 infrastructure/describe_deployment.py`. A new service or connection also needs an entry in `backend/topology.py` and in both layouts of `layout.ts`; `test_phase67` compares them.
- Infrastructure views have no Docker access and no controls. A service is healthy only after a successful check, a missing value is unavailable, and only a changed stored record may animate the graph. Read Kafka through metadata only: never consume, commit or create a group.
- `tests/reconcile_phase67.py` compares the infrastructure API with Docker, the Kafka tools and `psql` from the host.
- Build links to events, proofs, runs and wallets with `frontend/src/lib/navigation.ts`, and change URL filters with its `useUrlParams`, so that every “Back” link keeps working.
- API reads go through `store.snapshot()`: read-only, 3 s limit, JIT off. Keep JIT off, because compiling once caused timeouts.
- Overview says “reachable”, Infrastructure says “healthy”, proofs say “Anchor confirmed”. Only a fresh check may say “Verified”.
- `tests/reconcile_phase68.py` records and compares fingerprints of every row, evidence file, offset and model file. Record one before any approved live submission.
- Transaction network edges follow the money: payment sender → recipient, loan platform → borrower, repayment borrower → platform. Do not count `Transfer` logs or audit anchors.
- Reuse existing modules, avoid new dependencies, and add a new migration rather than editing an applied one.
- New API routes also need entries in `infrastructure/sentinel.nginx.conf` and the `frontend/vite.config.ts` proxy; both are allowlists. New migrations need an entry in the image's `.dockerignore`.

## Known limitations

- Synthetic holdout recall is 32.12% (elevated) and 18.14% (critical). Live events are unlabeled.
- Training data has no anomalous repayments and live repayment timing differs, so every live repayment observed so far is flagged (34 of 34 on 2026-12-23). Treat this as distribution shift.
- The raw critical cutoff for repayments is only 0.092 (payments 0.832), so small differences in timing are enough for a critical score.
- Events scored after the last report build have no explanation until it is rebuilt.
- Worker images may lag `simulator/local_chain.py` and `audit/verifier.py`. Compare behaviour before rebuilding; restart only affected services with `up -d --no-deps --wait <service>`.
- No reorganization has occurred live. Historical revisions are tested only on the disposable database and with intercepted responses.
- Browser suites fail under heavy CPU load. Check `uptime` before treating a timeout or a moved graph layout as a regression.
- Block timestamps are simulator-controlled and can differ from wall-clock time. Do not derive latency from them.

## Phase acceptance

Implement only the requested scope → focused tests → relevant regressions → check the running app → record measured results and limitations in the README → stop for review → commit only when authorized.
In reports, separate implemented, tested, independently verified, incomplete and unavailable.

## Roadmap

Check `git log` and `git status` for current state. The demonstration guide and the open work for phases 7 and 8 are in the README, Phase 6.8.
6.1 frontend foundation · 6.2 Transaction Lab · 6.3 D3 transaction network · 6.4 investigation · 6.5 audit and integrity lab · 6.6 ML evaluation and data quality · 6.7 infrastructure digital twin · 6.8 frontend integration · 7 Sepolia deployment (done) · 8 final validation
