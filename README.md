<p align="center">
  <img src="docs/assets/banner.png" alt="DeFi Sentinel: real-time DeFi anomaly detection with verifiable on-chain audit proofs" width="100%">
</p>

<p align="center">
  <a href="#architecture">Architecture</a> ·
  <a href="#application">Application</a> ·
  <a href="#results">Results</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="docs/README.md">Documentation</a>
</p>

DeFi Sentinel follows decentralized finance transactions from the smart contract to a verifiable audit record. It streams contract events through Kafka, scores each one with a machine learning model, and anchors the fingerprint of every critical alert on an Ethereum chain.

A contract can check that a transaction is valid. It cannot tell whether the transaction is unusual for that wallet, and an alert stored in a database can be changed later without leaving a trace. This project addresses both problems in one working system: contracts, streaming pipeline, model, audit trail and web application.

> **Status:** academic prototype. It uses test tokens on a local Anvil chain and on the public Sepolia testnet. Scores are experimental anomaly indicators, not proof of fraud.

## Key features

- **On-chain operations:** payments, loans and repayments through Solidity contracts, driven by reproducible scenarios or by hand.
- **Reliable streaming:** four Kafka topics, a transactional outbox, duplicate removal and handling of chain reorganizations.
- **Point-in-time features:** 11 model inputs computed only from what was known before each transaction.
- **Explained scores:** exact Shapley contributions of each input to the raw model output.
- **Tamper-evident alerts:** one SHA-256 digest per critical alert in an immutable registry, against which the evidence file can be checked at any time.
- **Investigation application:** seven linked workspaces, from live activity to model quality and infrastructure.

## Architecture

![Contract events and session files pass through Kafka to enrichment, scoring and audit; PostgreSQL holds the state that FastAPI and React present](docs/assets/architecture.svg)

| Stage | What happens |
|---|---|
| **Blockchain** | `DeFiPlatform` executes payments and loans in a test token and emits an event for each operation. |
| **Data engineering** | Workers collect events in block order, join them with off-chain sessions, and compute the features. Results and outgoing messages are committed together in PostgreSQL. |
| **Machine learning** | A frozen Random Forest scores each event from 0 to 100, calibrated per operation. A score from 95 is elevated, from 99 critical. |
| **Audit** | For a critical alert, the evidence is saved as a file and its digest is anchored in `AuditRegistry`. A later check hashes the file again and compares it with the chain. |

Read more: [architecture overview](docs/architecture/overview.md) · [data pipeline](docs/architecture/data-pipeline.md) · [contracts and audit proofs](docs/architecture/contracts-and-audit.md) · [machine learning](docs/architecture/machine-learning.md)

## Application

![Live Overview with transaction counts, hourly activity, score distribution and recent alerts](docs/assets/screenshots/overview.png)

<table>
  <tr>
    <td width="50%"><img src="docs/assets/screenshots/network.png" alt="Transaction network between wallets and the lending contract"><br><b>Transaction network.</b> Who paid whom, with severity and operation type.</td>
    <td width="50%"><img src="docs/assets/screenshots/integrity-lab.png" alt="Integrity Lab reporting a mismatch for a modified copy"><br><b>Integrity Lab.</b> One changed digit in a copy no longer matches the anchored digest.</td>
  </tr>
  <tr>
    <td><img src="docs/assets/screenshots/contributions.png" alt="Contributions of the model inputs for one loan"><br><b>Investigation.</b> Which inputs raised or lowered the raw model output.</td>
    <td><img src="docs/assets/screenshots/infrastructure.png" alt="Topology of services, topics and contracts"><br><b>Infrastructure.</b> Services, topics and contracts with their last observed state.</td>
  </tr>
</table>

The screenshots show recorded activity on the local chain. All workspaces are described in [Application and API](docs/architecture/application.md).

## Technology stack

![Solidity, Foundry, OpenZeppelin, Ethereum, Kafka, PostgreSQL, Python, scikit-learn, FastAPI, React, TypeScript, D3.js, Nginx and Docker](docs/assets/stack.png)

| Layer | Main versions |
|---|---|
| Blockchain | Solidity 0.8.30, OpenZeppelin Contracts 5.4.0, Foundry 1.11.0, web3.py 7.14.1 |
| Data and ML | Kafka 4.1.2 (KRaft), PostgreSQL 17.11, Python 3.12, scikit-learn 1.7.2 |
| Application | FastAPI 0.168, React 19, TypeScript 5.9, D3 7.9, Nginx 1.28 |

A Streamlit dashboard, the project's first interface, is still included.

## Results

### Model quality on synthetic data

The test split has 6,000 labelled events and was generated after the models were frozen.

| Severity threshold | Precision | Recall | False-positive rate |
|---|---:|---:|---:|
| Elevated, score from 95 | 70.96% | 32.12% | 4.62% |
| Critical, score from 99 | 85.76% | 18.14% | 1.06% |

![Precision-recall curves: the Random Forest stays above the three other candidates over most of the range](docs/assets/precision-recall.svg)

The deployed Random Forest has the highest average precision of the four candidates. It limits false alarms at the cost of recall: about two thirds of the synthetic anomalies are missed at the elevated threshold.

### Measured behaviour on test networks

| | Local Anvil | Ethereum Sepolia |
|---|---|---|
| Transactions | 128 operations, all scored | 13 in total, 3 of them business operations |
| Anchored proofs | 45 | 1, verified through a second RPC provider |
| Time to a score | 499 ms median from submission (64 samples) | 26 to 42 s from the block (3 samples) |
| Time to a confirmed proof | 432 ms median from the alert (45 samples) | About 37 s from the anchoring request (1 sample) |

These events have no labels, so precision and recall cannot be measured on them. Methods, full comparison and gas costs are in [Evaluation](docs/results/evaluation.md).

## Quick start

Requirements: Linux or WSL 2, Git, Python 3, Docker with Compose, and [Foundry](https://getfoundry.sh/) 1.11.0.

```bash
git clone https://github.com/Bjibjihamza/defi-fraud-detection.git
cd defi-fraud-detection
```

Then follow the [local deployment guide](docs/deployment/local.md), which gives the exact commands for four steps:

1. Configure the environment, build the contracts and deploy them to Anvil.
2. Regenerate the model from fixed seeds. Its checksum must match the approved one, or the ML worker refuses it.
3. Build and start the services.
4. Submit an operation in the Transaction Lab, or run a simulated campaign.

The application is then available at <http://127.0.0.1:3000>. The [demonstration guide](docs/development/demo-guide.md) proposes a seven-minute tour. The model file is not published in this repository.

## Deployments

**Anvil** is the default. The whole stack runs on one machine, and ports are bound to localhost.

**Ethereum Sepolia** uses a separate Compose project with its own data and keys. The recorded deployment of 23 December 2026 can be inspected on the public chain:

| Contract | Address |
|---|---|
| DemoToken | [`0x72050406fa1dF7EE7b56cA1FBea103aE172a4864`](https://sepolia.etherscan.io/address/0x72050406fa1dF7EE7b56cA1FBea103aE172a4864) |
| DeFiPlatform | [`0x5EA040988dC76652d0068c60E4c7c6A52dF179Fe`](https://sepolia.etherscan.io/address/0x5EA040988dC76652d0068c60E4c7c6A52dF179Fe) |
| AuditRegistry | [`0xD2A8D9398e53DddF8D2c43D81eE0B91f462571bc`](https://sepolia.etherscan.io/address/0xD2A8D9398e53DddF8D2c43D81eE0B91f462571bc) |

The [anchoring transaction](https://sepolia.etherscan.io/tx/0x591633328fce9e7cc26c2bf2f1e78db75f8ad88e23d9da32727a9f1de4a2ad70) and the other steps are listed in the [Sepolia guide](docs/deployment/sepolia.md).

## Limitations and future work

- **Synthetic training data.** Quality on real activity is unknown, and isolated large amounts are rarely detected.
- **Repayments are over-flagged.** All 34 repayments on Anvil were flagged, because their timing differs from the training data. Labelled, realistic repayment data is the first improvement needed.
- **A proof covers integrity, not truth.** It shows that the evidence did not change after anchoring, not that the prediction was right.
- **Not production-ready.** There is no authentication, professional contract audit or load test.

Next steps would be a throughput test, a recorded analyst decision for each alert, contract source verification on the explorers, and an installation rehearsal on a second machine. See the [full list of limitations](docs/results/evaluation.md#limitations).

## Repository structure

```text
blockchain/         Solidity contracts, Foundry tests, deployment scripts
simulator/          Reproducible scenarios and chain access
ingestion/          Event collector and session producer
processing/         Enrichment, features and live inference
machine_learning/   Datasets, comparative study, explanations, report
audit/              Evidence, anchoring and verification
backend/            FastAPI application and Lab job runner
frontend/           React application
dashboard/          Streamlit, the historical interface
database/           SQL migrations
infrastructure/     Compose overlays, Dockerfiles, Nginx configuration
tests/              Unit, integration, live and browser checks
docs/               Architecture, deployment, results and development
```

To change the project, start with [Maintenance and tests](docs/development/maintenance.md). The [development history](docs/development/history.md) keeps the dated acceptance records.

## Contributors

- Hamza BJIBJI
- Abderrahmane ELBOUK
- Youssef ECH-CHAHLAOUI
- Zouhair FEZZAZ

Developed at ENSA Tétouan, in the Big Data and Artificial Intelligence programme, for the *Blockchain Fundamentals* module (2026–2027), supervised by Pr. Imad SASSI.
