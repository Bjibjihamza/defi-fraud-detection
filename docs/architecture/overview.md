# Architecture overview

![Contract events and session files pass through Kafka to enrichment, scoring and audit; PostgreSQL holds the state that FastAPI and React present](../assets/architecture.svg)

## One transaction, step by step

1. The simulator or the Transaction Lab signs a payment, a loan request or a repayment through `DeFiPlatform`. It also writes the off-chain session to a file.
2. The **collector** reads the contract events in block order and publishes them to `transactions.onchain`. The **session producer** publishes the session to `transactions.offchain`.
3. The **enricher** joins both records by chain ID and transaction hash, computes 11 inputs from earlier events only, and publishes to `transactions.enriched`.
4. The **ML worker** scores the event with the frozen model. Elevated and critical events create an alert. Critical alerts also go to `alerts.critical`.
5. The **audit worker** writes the evidence file, computes its SHA-256 and anchors the digest in `AuditRegistry`.
6. **FastAPI** reads the stored state. **Nginx** serves the React application and forwards an allowlist of routes.

## Components

| Component | Responsibility | Code |
|---|---|---|
| Contracts | Test token, payments and loans, proof registry | [`blockchain/`](../../blockchain) |
| Simulator | Reproducible scenarios, chain access, deployment manifest | [`simulator/`](../../simulator) |
| Collector, session producer | Ordered ingestion of events and sessions | [`ingestion/`](../../ingestion) |
| Enricher, ML worker | Join, features, live inference | [`processing/`](../../processing) |
| Model study | Datasets, training, evaluation, explanations, report | [`machine_learning/`](../../machine_learning) |
| Audit worker, verifier | Evidence, anchoring, verification | [`audit/`](../../audit) |
| API, simulation runner | Read API, queued Lab jobs | [`backend/`](../../backend) |
| Web application | Seven workspaces | [`frontend/`](../../frontend) |
| Streamlit | Historical interface | [`dashboard/`](../../dashboard) |
| Database | Additive SQL migrations | [`database/`](../../database) |
| Deployment | Compose overlays, images, proxy configuration | [`infrastructure/`](../../infrastructure) |

## Delivery and consistency

- **Transactional outbox.** A worker commits its result and its outgoing message in the same PostgreSQL transaction, then publishes the message and commits its Kafka offset.
- **At-least-once delivery.** A crash can repeat a message. Consumers remove duplicates with the event ID `chain_id:tx_hash:log_index`, plus a revision number.
- **Reorganizations.** A changed block hash rewinds to the last common block. Events of the abandoned branch are retracted, and replacements get a new revision. This was tested on disposable chains and databases. No reorganization occurred in the retained deployments.
- **Exact values.** Token amounts, wei and loan IDs are integers in storage and decimal strings in JSON. Timestamps are UTC.

## Deployments

| | Anvil (default) | Ethereum Sepolia |
|---|---|---|
| Chain ID | 31337 | 11155111 |
| Compose project | 12 services, 2 networks, 3 volumes | Separate project, 7 services |
| Database schema | `defi_stream` | `defi_sepolia` |
| Published ports | 3000, 8000 and 8501, on 127.0.0.1 only | None |
| Web application | Yes | No |
| Guide | [Local deployment](../deployment/local.md) | [Sepolia](../deployment/sepolia.md) |

The two environments share no data, keys or network. The code refuses every other public network, including mainnet.

## Security boundaries

- PostgreSQL, Kafka and the Anvil RPC stay on an internal Docker network. Signing stays on the server side.
- The API can only queue validated Lab and simulation jobs. One runner executes them, one at a time.
- Evidence and the model are mounted read-only where they are only read. Evidence is served only for an alert that has a proof record.
- There is no user authentication. The application is meant for local use and must not be exposed to a public network.
