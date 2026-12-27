# Evaluation and limitations

Three kinds of results are kept apart on this page:

- **Model quality** is measured on labelled **synthetic** data.
- **System behaviour** is measured on the local Anvil deployment, whose events have no labels.
- **Sepolia** is a small public demonstration.

All values were recorded by 23 December 2026.

## Model quality

The test split has 6,000 synthetic events: 4,440 normal and 1,560 anomalous. It was generated after the models were frozen.

![Precision-recall curves: the Random Forest stays above the three other candidates over most of the range](../assets/precision-recall.svg)

### Comparison at the elevated threshold

| Model | Precision | Recall | F1 | False-positive rate | Average precision | ROC AUC |
|---|---:|---:|---:|---:|---:|---:|
| **Random Forest (deployed)** | **70.96%** | **32.12%** | **0.442** | 4.62% | **0.588** | **0.749** |
| Isolation Forest per operation | 60.78% | 18.97% | 0.289 | 4.30% | 0.454 | 0.692 |
| Global Isolation Forest | 59.42% | 16.99% | 0.264 | 4.08% | 0.467 | 0.698 |
| Statistical rules | 62.50% | 12.18% | 0.204 | 2.57% | 0.442 | 0.669 |

### Deployed model at both thresholds

| Threshold | Precision | Recall | False-positive rate | True negatives | False positives | False negatives | True positives |
|---|---:|---:|---:|---:|---:|---:|---:|
| Elevated, from 95 | 70.96% | 32.12% | 4.62% | 4,235 | 205 | 1,059 | 501 |
| Critical, from 99 | 85.76% | 18.14% | 1.06% | 4,393 | 47 | 1,277 | 283 |

The operating point favours few false alarms. As a consequence, the model misses about 68% of the synthetic anomalies at the elevated threshold and 82% at the critical one.

### Recall by scenario

| Anomalous scenario | Events | Elevated | Critical |
|---|---:|---:|---:|
| S2, unusual amounts | 201 | 8.5% | 0.0% |
| S3, bursts of payments | 529 | 46.1% | 24.8% |
| S4, new recipients | 451 | 10.4% | 1.8% |
| S6, repeated loan requests | 379 | 50.9% | 38.0% |

The model recognizes frequency and loan patterns better than isolated large amounts or new recipients.

### Checks

- No event, wallet, contract, session or campaign seed is shared between any two of the six dataset splits.
- All 37,000 feature vectors were recomputed from earlier events and matched.
- The recorded metrics were reproduced by scoring the test split again with the frozen models.

### First experiment

The first global Isolation Forest reached 83.73% recall, but flagged 74.88% of normal events at its elevated threshold. It used one score scale for three different operations. This result led to the comparative study. The two experiments have different test splits, so their figures must not be compared directly. Details are in the [history](../development/history.md#phase-4-models).

## System behaviour on Anvil

The retained deployment processed 128 transactions: 57 payments, 37 loans and 34 repayments. All 128 were scored. One was scored without its session, which arrived 94 seconds late. No message was rejected.

| Operation | Events | Normal | Elevated | Critical |
|---|---:|---:|---:|---:|
| Payment | 57 | 45 | 12 | 0 |
| Loan issued | 37 | 17 | 2 | 18 |
| Loan repaid | 34 | 0 | 7 | 27 |
| **Total** | **128** | **62** | **21** | **45** |

All 45 critical alerts have a confirmed proof. These counts describe model output. They do not measure accuracy, because the events have no labels.

| Duration | Samples | Median | 95th percentile |
|---|---:|---:|---:|
| Submission to receipt | 64 | 8 ms | 109 ms |
| Correlation and features | 128 | 76 ms | 309 ms |
| Model call | 128 | 40 ms | 147 ms |
| Submission to stored prediction | 64 | 499 ms | 1,175 ms |
| Alert to confirmed proof | 45 | 432 ms | 1,449 ms |
| Submission to confirmed proof | 27 | 944 ms | 1,643 ms |

The measurements come from one shared development machine with immediate block production. They are not a throughput or load test. Submission times exist only for operations started in the Lab.

## Sepolia demonstration

Thirteen transactions succeeded, for 16,435,484 gas and about 0.00164 test ETH. Three were business operations and one anchored a proof.

| Operation | Score | Severity |
|---|---:|---|
| Payment, 12.5 DUSD | 49.1 | Normal |
| Loan issued, 60 DUSD | 85.3 | Normal |
| Loan repaid, 60 DUSD | 100.0 | Critical |

The evidence was verified through a second RPC provider: `VERIFIED` for the original, `MISMATCH` for a copy with one changed digit. From the anchoring request to the confirmed proof, the single measurement was 36.7 seconds, including two further blocks. Transactions are listed in the [Sepolia guide](../deployment/sepolia.md).

| Gas | Anvil | Sepolia | Ratio |
|---|---:|---:|---:|
| Payment | 44,731 | 151,451 | 3.39 |
| Loan issued | 118,794 | 398,654 | 3.36 |
| Loan repaid (partial on Anvil, full on Sepolia) | 54,337 | 166,871 | 3.07 |
| Proof anchor | 94,391 | 352,251 | 3.73 |

## Limitations

### Model

- Every quality figure comes from synthetic data. Precision and recall on real activity are unknown.
- Large isolated amounts are almost invisible to the model (scenario S2).
- A score is a rank among normal validation events. It is an anomaly indicator, not a probability or proof of fraud.
- Explanations cover 125 of the 128 Anvil predictions. They explain the raw model output, not the 0–100 score.

### Repayments

**Every live repayment was flagged:** 34 of 34 on Anvil and the only one on Sepolia. This reflects a distribution shift, not evidence of fraud.

- The median gap since the previous operation is 60 seconds on Anvil, against 450 seconds in the validation data.
- No dataset contains an anomalous repayment, so repayment recall has never been measured.
- The raw critical cutoff is only 0.092 for repayments, against 0.832 for payments. Small timing differences are enough to cross it.

### Proofs

- A proof shows that the evidence is unchanged since anchoring. It does not validate the prediction.
- On Anvil, one operator controls the chain, the issuer and the database. On Sepolia, the project still controls the issuer.
- The contracts have not had a professional security audit, and their source is not verified on the explorers.

### System

- Throughput and behaviour under load were not measured.
- No reorganization occurred in the retained deployments; the handling was tested in disposable environments.
- There is no analyst decision workflow, no authentication, no scheduled backup and no hosted deployment.
- A complete installation on a second machine has not been rehearsed.
- The web application shows the local chain only.
