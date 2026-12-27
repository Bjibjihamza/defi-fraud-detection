# Development history

This page records how the project was built and what was measured at each step. The records describe the state **on their date**; counts such as 125 or 128 events differ for that reason. For the current behaviour, read the [architecture](../architecture/overview.md) and the [evaluation](../results/evaluation.md).

The names of Compose files, images, tests and consumer groups still use these phase numbers.

| Phase | Date | Content | Commit |
|---|---|---|---|
| 1 | 20 Dec 2026 | Local chain, Kafka and PostgreSQL | `e06f60d` |
| 2 | 20 Dec 2026 | Solidity contracts and simulator | `f8dfedc` |
| 3 | 20 Dec 2026 | Kafka ingestion and features | `94f3e6c` |
| 4 | 21 Dec 2026 | Datasets, models and evaluation | `138dd84` |
| 5 | 21 Dec 2026 | Live inference and audit proofs | `f4900b4` |
| 6 | 21 Dec 2026 | Monitoring API and Streamlit | `7ea8acc` |
| 6.1 | 21 Dec 2026 | React application | `008bd3b` |
| 6.2 | 22 Dec 2026 | Transaction Lab | `653297a` |
| 6.3 | 22 Dec 2026 | Transaction network | `1e5c6bc` |
| 6.4 | 22 Dec 2026 | Investigation Center | `273c871` |
| 6.5 | 23 Dec 2026 | Blockchain audit and Integrity Lab | `67feac4` |
| 6.6 | 23 Dec 2026 | ML evaluation and data quality | `651690e` |
| 6.7 | 23 Dec 2026 | Infrastructure digital twin | `ca46b52` |
| 6.8 | 23 Dec 2026 | Integration and demonstration | `2855c68` |
| 7 | 27 Dec 2026 | Sepolia, deployed on 23 December | `ce7e13d` |

## Main decisions

- **From Isolation Forest to Random Forest.** The first global Isolation Forest flagged 74.88% of normal test events, because three operations shared one score scale. The comparative study added per-operation calibration and labelled training data, and selected the Random Forest on validation.
- **From Streamlit to React.** Streamlit covered the first monitoring needs. The React application added linked workspaces; Streamlit remains as the historical interface.
- **Stricter test access.** A test damaged live records on 22 December. They were restored and verified, and tests can no longer write to the active database. See [the incident](#database-incident-and-safeguards).

# Acceptance records

## Phase 2: contracts and simulator

Foundry passed 23 tests, including 256 fuzz cases for partial and full repayment. The seed-42 campaign mined 32 successful transactions on chain 31337 and emitted 16 `Payment`, 8 `LoanIssued` and 8 `LoanRepaid` events. A second run reproduced all 32 actions and relative block timestamps. The verifier checked the corresponding session records, exact DUSD balance changes and loan status at each receipt block. It also read back the sample `ProofAnchored` entry and matched its digest to the original file bytes.

## Phase 3: streaming

The reference validation matched all 32 accepted logs and session records. Kafka held 32 on-chain records, 32 sessions and 32 feature upserts. Database ingestion to enrichment averaged 231 ms (p95 255 ms) for that backfill. For the next eight live events, the same interval averaged 118 ms (p95 132 ms). These figures use database wall-clock timestamps. Anvil block timestamps follow the simulator's seeded timeline.

The isolated integration test in `tests/exercise_phase3.py` covered both arrival orders, duplicates, invalid messages, missing and late context, orphan retractions and loan-state reconstruction. A disposable Anvil rollback produced an upsert, a retraction and a replacement upsert. The PostgreSQL checkpoints survived worker restart, and replaying an unsent outbox row preserved its feature record and message ID.

## Phase 4: models

### Original experiment

The Isolation Forest uses 200 trees, a 512-row subsample, all features per tree, no bootstrap, automatic contamination and seed 731. Numerical features undergo `log1p`, training-median imputation with missingness indicators, then robust scaling. Booleans pass through and operation type uses fixed one-hot columns. The rule baseline takes the maximum ratio to the training 95th percentile for the operation across amount, amount ratio, and one-minute and one-hour counts.

The training command fits both detectors and preprocessing on the normal training split. It uses validation scores to map each model's raw anomaly score linearly between its validation 1st and 99th percentiles, clipped to 0–100. The elevated cutoff maximizes validation F1, with ties favoring a lower false-positive rate and a higher cutoff. The critical cutoff is above elevated and maximizes validation recall at a validation false-positive rate of at most 2%. The risk indicator expresses relative anomaly severity. It does not estimate the probability of fraud. Evaluation loads the frozen artifact and checks that test campaigns are disjoint from fit and validation campaigns.

The artifact directory contains `model.joblib` and `metadata.json` with the learned preprocessing, feature order, thresholds, dependency versions and provenance. Load joblib artifacts from a trusted source. The evaluation directory contains `metrics.json`, `precision_recall.png` and `confusion_matrices.png`. Metrics include both alert cutoffs and breakdowns by scenario, operation and campaign. Single-class groups have undefined average precision.

### Held-out results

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

## Phase 4: comparative study

The original dataset, model, test metrics and live predictions remain under `data/ml/phase4-{dataset,model,evaluation,live}/`. The study uses the original 10,000 normal rows for both Isolation Forest approaches and the statistical baseline. A separate set of 12 labeled synthetic campaigns trains the Random Forest. All study splits use the original scenario generator and the same 11 point-in-time features.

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

## Phase 5: inference and proofs

All 43 reference events matched the frozen offline predictions exactly. They produced 25 normal, eight elevated and ten critical predictions. Six additional simulator events flowed through collection, enrichment and inference automatically, bringing totals to 49 predictions, 22 alerts and 14 confirmed proofs. All 14 evidence files matched the registry and PostgreSQL receipt records. One changed digit produced a digest mismatch and changed 118 of 256 digest bits. Missing, pending and unavailable verification states were exercised.

The six-event streaming run averaged 40.94 ms inside the scoring call (58.97 ms p95) and 294.88 ms from enrichment persistence to prediction persistence (400.60 ms p95). Its four critical alerts averaged 504.75 ms from alert to confirmation, including 342.46 ms before sending and 162.28 ms from submission start to receipt observation. No additional confirmation blocks were required. Receipt observation includes RPC and worker polling. Using wall-clock simulator submission timestamps with one-second precision, the mean submission-to-score interval was 1.14 s and submission-to-proof was 1.67 s. Simulated block timestamps are separate from these measurements. Successful anchors used 94,367–94,391 gas each, with effective gas prices of 1,000,000,008–1,000,000,014 wei in this run.

The disposable run recovered a mined failure after restoring the audit role. Duplicate delivery and restart recovered the same proof transaction. A chain rollback retained the old prediction and proof history, then produced revision 1 when the same simulator transaction was included on the replacement branch.

The model emits experimental anomaly scores. The synthetic test recall remains 32.12% elevated and 18.14% critical, and the synthetic data has no anomalous repayment labels. The local repayment cadence differs from the synthetic test distribution. The proof establishes file integrity and its registry record, while fraud assessment requires investigation.

## Phase 6: API and Streamlit

The Phase 5 baseline loaded as 49 canonical transactions and predictions, 22 alerts and 14 confirmed proofs. Launching high-value payments from the browser added three scored payments. A loan-cycle run started through the API added nine scored events, including six alerts and four confirmed proofs. A second launch during an active job returned HTTP 409. The live totals reached 61 predictions, 28 alerts and 18 confirmed proofs.

Chromium verified all five pages, their navigation, pagination, filters, record details, charts, evidence uploads and the 390-pixel mobile layout. The API returned the expected results for original and modified evidence, missing proofs, pending confirmations and unavailable dependencies. The original eight project services and the three monitoring services were healthy.

## Phase 6.1: React application

The Phase 6.1 acceptance run displayed 64 canonical transactions and predictions, 29 active alerts, and 18 confirmed proofs. Before-and-after checks matched the persisted transaction, prediction, and proof rows and the frozen model checksum. All 12 local services were healthy.

## Phase 6.2: Transaction Lab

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

## Phase 6.3: transaction network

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

### Limits of phase 6.3

- The endpoint evaluates its joined query over the full event table before applying `limit`. This is fast for hundreds of events but was not measured for large histories.
- Individual mode is dense when two wallets share dozens of events. Aggregated mode is clearer.
- Loans and repayments keep the known distribution shift: all 33 live repayments are flagged. Severity describes a model score, not a wallet.
- Live balances cover configured wallets and the lending pool only.

## Phase 6.4: Investigation Center

- **Reconciliation.** All 125 events, 125 predictions (61 normal, 21 elevated, 43 critical), 64 alerts and 43 confirmed proofs match single-table reads. So do all 1,375 stored input values, every recorded lifecycle time and all 125 receipts. Ten sort orders, 15 filter combinations and two page sizes match an independent scan.
- **Point-in-time history.** For every event, `amount`, `avg_amount`, `new_recipient`, `active_loans` and `history_missing` were recomputed from the earlier events alone and equal the stored inputs.
- **Rare states.** One live payment was scored without its session, which arrived 94 seconds later; its page says so. Pending predictions, failed proofs, replaced and removed events, and missing receipts were tested on the disposable database or in the browser with changed responses.
- **Latency**, median (maximum) of 15 sequential requests inside the API container: list 37 ms (108 ms), alerts by score 39 ms (55 ms), detail 39 ms (67 ms), execution 64 ms (101 ms). In headless Chromium the first table appeared after 1.0 seconds and an investigation after 0.9 seconds.
- **Defects found and fixed.** Opening a historical revision returned an error. Two filter changes made in quick succession could restore a filter that had just been cleared; the graph page had the same fault. Clearing filters left invalid text in its box.

### Limits of phase 6.4

- All 33 live repayments are flagged, 26 critical and 7 elevated. The synthetic data has no anomalous repayments and live repayment timing differs, so these alerts reflect distribution shift. The page says this on every repayment.
- Of the 43 critical alerts, 17 are loan originations and 26 are repayments. No live payment has been scored critical.
- Command-line campaigns keep no run record, so their events cannot be found with the run filter.
- The list query evaluates the full joined history before paging. It was not measured beyond 125 events.
- No analyst decisions or per-event feature contributions.

## Phase 6.5: audit

- **Reconciliation.** For all 43 proofs, the file bytes, SHA-256, PostgreSQL record, registry entry, `ProofAnchored` log, anchor receipt, alert and event revision agree, and the verifier returns `VERIFIED`.
- **Tampering.** On one loan origination and one repayment, the original and the restored bytes were `VERIFIED`. One digit, a text field, an added space, a removed line break, reserialized JSON, malformed JSON and binary data were each `MISMATCH`. The distances were 107 to 145 of 256 bits and equal an independent calculation.
- **Performance** (n = 43). Gas 94,355 to 94,391, total 4,058,609. Alert to confirmed proof: mean 604 ms, median 427 ms, maximum 2.05 s. Anchor submission to receipt: mean 257 ms, median 243 ms, maximum 855 ms.
- **Security.** Ten traversal and unknown-identifier requests exposed no file through the API or the proxy. Oversized, empty and wrongly typed uploads were refused, and an uploaded script was shown only as text. Chain height, issuer nonce, six database tables and all evidence files were unchanged afterwards.
- **Simulated states.** Pending, failed, conflicting, orphaned, historical and missing proofs, and an unavailable registry, do not occur in the live data. They were tested on the disposable database or with changed responses in the browser.
- **Latency**, median (maximum) of 15 sequential requests inside the API container, on a busy machine (load average 9.6 on 6 cores): summary 102 ms (261 ms), list 126 ms (260 ms), detail 42 ms (76 ms), evidence 37 ms (94 ms), chain 75 ms (268 ms), verify 64 ms (235 ms).

### Limits of phase 6.5

- The registry shows that evidence is unchanged since anchoring. It does not show that the evidence was right when written, that the prediction was correct, or that fraud occurred.
- One operator runs the chain, the issuer and the database, so the anchor has no independent guarantee.
- The verifier reads the registry through the same API. For a check without it, use `python -m audit.verifier` as in Phase 5.
- No live payment has a proof, because none has been scored critical.
- The Integrity Lab does not edit files that contain carriage returns or invalid UTF-8, because a text box would change them. It still verifies them.
- The Integrity Lab's list shows the newest 100 confirmed proofs. Older ones open from the proof page.
- The list query joins the full history before paging. It was not measured beyond 43 proofs.

## Phase 6.6: machine learning

- **Metrics.** All reported values were reproduced. Random Forest, elevated: precision 70.96%, recall 32.12%, F1 0.442, false positive rate 4.62% (TN 4,235, FP 205, FN 1,059, TP 501). Critical: 85.76%, 18.14%, 0.299 and 1.06% (4,393, 47, 1,277, 283). Average precision 0.588, ROC area 0.749.
- **Data.** 37,000 scored events in six splits match their manifests. No two splits share an event, wallet, contract, session or campaign seed. 46 regenerated files are byte-identical to the originals.
- **Live records.** For 125 of 125 events, the features equal a recomputation from earlier events, and the frozen model reproduces the stored score. One event had no session context in time.
- **Explanations.** 125 of 125 live predictions, with a largest additivity error of 1.9 × 10⁻¹⁵.
- **Repayments.** 33 live repayments: 26 critical, 7 elevated, none normal. The median time since the previous operation is 60 s live and 450 s in the reference; the differences are 0.94 for this input and 0.96 for the number of operations in the last minute. A repayment is critical above a raw output of only 0.092, against 0.832 for a payment.
- **Reference medians.** Phase 4 reported 526 s and this page reports 450 s. Both are correct medians of `time_since_last_tx`, for different synthetic splits. 526 s covers the 1,335 repayments of the revised **test** split. 450 s covers the 870 repayments of the revised **validation** split, which this page uses because it calibrates the score. All repayments in both splits are normal. The other splits range from 486 s (original training) to 615 s (original test), so 60 s live is far below all of them.
- **Fresh installation.** Without a report, 8 core routes answered normally and 7 report routes answered 503. The build then worked from the documented files alone, and the running API used the new report without a restart.
- **Latency** through Nginx, median (maximum) of 12 sequential requests on a busy machine: static routes 4 to 8 ms (17 ms), shift 43 ms (53 ms), quality 113 ms (195 ms).

### Limits of phase 6.6

- All performance results describe synthetic data. Live events have no reliable labels, so live accuracy, precision, recall and false positive rate cannot be measured.
- No dataset contains an anomalous repayment. Recall for repayments has never been measured.
- The live sample is small, and events of one wallet depend on each other. A difference may explain alerts, but does not prove that they are wrong.
- No training event lacked `time_since_last_tx`, so the model has no missing-value indicator for it. It treats a wallet's first live operation as if the gap were the training median of 197 s.
- The contributions replace inputs independently, so some compared combinations may not occur in practice. Events scored after the last report build have no explanation.
- The fresh-installation rehearsal used copies of the retained Phase 4 outputs and a copy of the live database. It did not repeat the training or start a new chain.
- The curves show up to 300 of the distinct scores per model. Average precision and ROC area use all of them.
- Unavailable, damaged and empty states do not occur in the live data. They were tested with temporary files and changed browser responses.

## Phase 6.7: infrastructure

- **Deployment.** All 12 running containers match the page in image name, networks, ports, mounts and health. None is privileged or mounts the Docker socket.
- **Telemetry.** Kafka offsets and lag equal the output of the Kafka tools: 125, 125, 125 and 43, with lag 0 in all three groups. Record counts equal `psql`. Block, contracts, checkpoint, thresholds and four recomputed durations agree with their sources.
- **Unchanged.** The checks left 125 transactions, 125 predictions, 64 alerts, 43 proofs, all evidence files, the frozen model and all consumer offsets as they were. No transaction was submitted.
- **Latency** of a new status result through Nginx: median 199 ms, maximum 308 ms, in 6 requests on a busy machine.

### Recorded durations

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

### Limits of phase 6.7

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

## Phase 6.8: integration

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

### Limits of phase 6.8

- **Repayments:** all 34 live repayments are flagged, 27 critical and 7 elevated. No live payment has been scored critical.
- **Explanations** cover the 125 events of the last report build, not the three new ones.
- **Example hashes** in the guide belong to this deployment.
- **“Back”** history lives in the browser tab. A link opened in a new tab offers the default destination.
- **Screenshots** of whole pages cut the fixed side bar at the window height. The page itself does not.
- The limitations of each earlier phase still apply.

## Phase 7: Sepolia

See [Ethereum Sepolia deployment](../deployment/sepolia.md).
