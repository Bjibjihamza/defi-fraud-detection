# Application and API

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

## Terms on the pages

| Label | Meaning |
|---|---|
| Reachable (Overview) | The dependency answered the API. This is not Docker health. |
| Healthy (Infrastructure) | A check of that service succeeded recently. |
| Anchor confirmed | The anchoring transaction was mined and recorded. The evidence was not checked by this label. |
| Verified | The exact bytes were hashed now and equal the digest in `AuditRegistry`. |
| Normal, Elevated, Critical | Experimental score below 95, from 95, from 99. Not proof of fraud. |

## Transaction Lab

`/transaction-lab` submits operations to the local chain. Its Wallet Explorer reads DUSD balances, test ETH balances, and current loan debt directly from local Anvil. Wallet history uses canonical transactions already persisted by the stream. Addresses in the deployment manifest are separated into signing wallets, receive-only wallets, and deployed contracts.

Manual payments, loan issuance, and partial or full repayment use the deployed DeFiPlatform contract. The API queues validated jobs in PostgreSQL. The existing runner executes them asynchronously through the configured unlocked test accounts on chain 31337. It checks the selected wallet, balance, allowance, loan ownership, remaining debt, and pool limit or liquidity as applicable. A shared queue and Anvil lock serialize writes with the existing simulation dashboard and coordinate submission with the audit worker. Test accounts and RPC stay server-side.

The API is available at [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs) and through the Sentinel same-origin `/api` prefix. Responses use `schema_version: 1`. Token raw units, ETH wei, and loan IDs are strings. Display amounts use the token's live decimals.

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

## Transaction network

`/transaction-network` draws canonical DUSD movements as an interactive D3 force graph. It is read-only. Data comes from one endpoint, `GET /network`.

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

### Network API

`GET /network` accepts `limit` (1–1000, default 500), `window_seconds` or `start`/`end`, repeated `operation` and `severity` (including `PENDING`), `wallet` (address, address prefix or part of a label), `min_amount`, `max_amount`, `tx_hash` (or prefix) and `run_id`. All filters combine. The response holds the newest matching events, their wallets with lifetime totals, recent runs, and `matched_events` with `truncated`.

- Block timestamps run ahead of wall-clock time on the local chain, so `window_seconds` ends at the latest event, not at the current time.
- Run filtering relies on recorded transaction hashes. Events from runs started on the command line have no run.

Aggregated relationships is the default mode. The page loads the newest 500 matching events and always states whether the result is complete or partial. It also explains that relative ranges count back from the latest indexed event. Switching modes keeps node positions and zoom.

The page polls every 5 seconds, one request at a time. Unchanged responses cause no work in the graph. Positions, zoom and selection survive refreshes, and only newly discovered wallets restart the simulation. Individual mode draws at most the newest 300 events; statistics, the list and aggregated mode cover every returned event.

## Investigation Center

`/investigation` searches every recorded event and explains how one event was scored. It is read-only: it submits no transaction and stores no analyst decision.

| URL | View |
|---|---|
| `/investigation` | All transactions, with filters, sorting and pages held in the URL |
| `/investigation?view=alerts` | Elevated and critical alerts |
| `/investigation/<event_id>?revision=<n>&section=<name>` | One event revision. Sections: overview, `features`, `history`, `audit`, `technical` |
| `/investigation/alerts/<alert_id>` | Redirects to the event revision that raised the alert |

An event is identified by `chain_id:tx_hash:log_index` and its revision, because one transaction can emit several events. Live Overview, the graph panels and completed Lab operations link here, and the back link returns to the originating page with its filters. An event links back to the graph with its transaction or wallet selected.

- **Score.** The percentage of normal synthetic validation events of the same operation that had a lower raw model output. It is not a probability of fraud. The interface rounds scores down to one decimal, so 98.97 reads 98.9 and never contradicts its elevated severity. The validation counts come from the frozen model's `metadata.json`, mounted read-only, and are shown only when its version equals the version that scored the event.
- **Model inputs.** The 11 values stored with the prediction, unchanged. Zero, “No”, unavailable and unrecorded are shown differently. For unavailable numeric inputs, the frozen preprocessing uses the training median; only the two averages also have a missing-value indicator. Contributions to the raw model output are described in [Event explanations](machine-learning.md#event-explanations).
- **Wallet history.** Only canonical events strictly before the selected position, as in the feature computation. Loans are rebuilt from earlier loan events. The page links separately to the current wallet state. A historical revision shows no history, because the chain before it may have changed.
- **Lifecycle.** Only recorded wall-clock times. Submission and receipt times exist only for Lab operations; other events show “Not recorded”. Block time is excluded because the simulator controls it.
- **Proof.** A confirmed proof shows that the evidence was not changed after anchoring. It does not show that the prediction is correct. The page links to the proof in Blockchain Audit, where the evidence can be verified.

### Investigation API

- `GET /investigation/events` returns up to 100 rows per page. Sort by `time`, `amount`, `score`, `operation` or `detected`. It accepts the `/network` filters (without `window_seconds`) plus `alerts_only`, `min_score`, `max_score`, repeated `audit_status`, `alert_id` and `scope` (`canonical`, `historical`, `all`). Unscored events sort last and never match a score range.
- `GET /investigation/events/{event_id}?revision=` returns identity, prediction, stored inputs, lifecycle, alert, proof and earlier wallet history, using a fixed number of queries.
- `GET /investigation/events/{event_id}/execution?revision=` reads the receipt, decoded events and registry entry from Anvil. It is separate so that a chain outage does not hide database records.

The existing `/transactions` and `/alerts` routes are unchanged. They lack score, proof and run filters and sorting.

## Blockchain audit and Integrity Lab

`/blockchain-audit` lets anyone check stored evidence against the digest anchored in `AuditRegistry`, and see what happens when a copy is changed. It is read-only: it submits no transaction and stores no upload or result.

| URL | View |
|---|---|
| `/blockchain-audit` | Stored totals, performance of confirmed anchors, and what a proof establishes |
| `/blockchain-audit/proofs` | All proofs, with filters, sorting and pages held in the URL |
| `/blockchain-audit/proofs/<alert_id>` | One proof: evidence, verification, original transaction, anchor transaction and lifecycle |
| `/blockchain-audit/lab?alert=<alert_id>` | Integrity Lab: change a copy of the evidence and verify it |

Live Overview, the graph, finished Lab operations and the Investigation Center link to the proof.

The five results are defined in [Verification](contracts-and-audit.md#verification). The browser hashes the bytes itself and rejects an answer whose digest, alert or HTTP status does not fit. Hashing, uploads and downloads use the original bytes. In the Integrity Lab, a field edit replaces only that value's characters. The bit grid, Hamming distance and changed fields are calculated in the browser from the two actual byte sequences.

### Audit API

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

## Machine learning and data quality

`/ml-data-quality` documents how the frozen model was built, how it performed on synthetic test data, and how live data differs. It is read-only: it trains nothing, changes no threshold and stores nothing.

| URL | View |
|---|---|
| `/ml-data-quality` | Method, frozen model, preprocessing, calibration and the reason for selection |
| `/ml-data-quality/evaluation` | Four candidates on the same test split, confusion matrix, PR and ROC curves, scores by class, threshold exploration, and the original experiment shown separately |
| `/ml-data-quality/data-quality` | Datasets, checks with denominators and sources, missing values, leakage controls, timeliness, and the 11 inputs with their distributions |
| `/ml-data-quality/shift` | Live events against normal synthetic validation events of the same operation, and the repayment limitation |
| `/ml-data-quality/explainability` | Permutation importance, impurity importance, and exact contributions for one event |

The Investigation Center links to these pages and shows the contributions of the selected event under “Model inputs”.

### ML API

All routes accept only GET. No route takes a file path or returns a dataset record.

| Route | Content |
|---|---|
| `/ml/model`, `/ml/datasets`, `/ml/explainability` | Report sections with build time and checksum |
| `/ml/evaluation?scope=` | Results for `ALL` or one operation |
| `/ml/features?name=` | Histograms and quantiles of one input, by split, operation and class |
| `/ml/explanations/{event_id}` | Contributions, or `NOT_COMPUTED` unless the stored inputs, score, revision and model match exactly |
| `/ml/coverage` | Build time, and how many current predictions have an explanation |
| `/ml/quality`, `/ml/shift` | Measured from PostgreSQL on each request, in a read-only snapshot. Only `/ml/quality` works without the report |

### Report integrity

The static results come from an [optional offline report](../deployment/local.md#build-the-ml-report).

The API reads the files on every request and reuses a parsed result only for identical bytes. File time and size are not used, because both can stay the same when a file is replaced. A report is refused with HTTP 503 when any of these fail:

- its own SHA-256, and the SHA-256 of the mounted model metadata;
- agreement with the frozen model: version, features, parameters, thresholds, calibration, and the checksums of the training and validation files;
- agreement with itself: each rate follows from its confusion counts, and the threshold sweep matches the counts at 95 and 99;
- the expected structure of every section;
- for explanations, the SHA-256 recorded in the report.

After an error the pages drop earlier report results instead of showing them. Responses carry `Cache-Control: no-store`. The checksums detect damage and mix-ups. They are not signatures: someone who can write to `data/ml` could build a consistent false report. `test_phase66_ml` detects that by scoring the test split itself.

## Infrastructure monitoring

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

### Infrastructure API

All routes accept only GET and answer with `Cache-Control: no-store`.

| Route | Content |
|---|---|
| `/infrastructure/topology` | Nodes, connections, configured containers, networks and contracts |
| `/infrastructure/status` | One result per check, service states, chain, Kafka, database and stages |
| `/infrastructure/performance` | Durations with their exact boundaries, and anchoring gas |

## Core monitoring API

Interactive documentation is served at <http://127.0.0.1:8000/docs> when the stack runs.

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

## Streamlit: the historical interface

The first interface, on port 8501, has five views: Overview, Transactions, Risk Alerts, Blockchain Audit and Simulation. It uses the same API and remains part of the deployment. New features exist only in the React application.
