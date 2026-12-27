# Machine learning

The deployed detector is a frozen Random Forest, `random_forest-v2-2d1e66f40d4c`. It scores payments, loan originations and repayments from the [11 point-in-time inputs](data-pipeline.md#the-11-model-inputs). Results are in [Evaluation](../results/evaluation.md).

## Data and protocol

All training, validation and test data is synthetic. Each split has its own wallets, contracts, campaigns and event identifiers.

| Split | Campaigns | Normal | Anomalous |
|---|---:|---:|---:|
| Supervised training | 12 | 8,685 | 3,315 |
| Validation | 8 | 2,878 | 1,122 |
| Final test | 10 | 4,440 | 1,560 |

1. Four candidates were fitted: a global Isolation Forest, one Isolation Forest per operation, a Random Forest and a statistical rule baseline. The two Isolation Forest approaches and the baseline learn from 10,000 normal events. The Random Forest learns from the labelled supervised split.
2. The Random Forest was selected on validation recall at the elevated false-positive budget.
3. The models were frozen, and only then was the test split generated.

Normal activity also contains large payments, batches, new recipients and overlapping loans, so the classes overlap. Identifiers, scenario names, seeds and absolute timestamps are never model inputs.

## Model and preprocessing

- 300 trees, maximum depth 10, minimum leaf size 12, square-root feature sampling, balanced subsample weights, seed 731.
- `log1p` on numerical inputs, training-median imputation with missingness indicators, robust scaling, and fixed one-hot columns for the operation.

## Score and thresholds

The score is the percentage of normal validation events **of the same operation** whose raw output is strictly lower. It is not a probability of fraud.

| Severity | Score | Validation false-positive budget, per operation |
|---|---:|---:|
| Elevated | from 95 | 5% |
| Critical | from 99 | 1% |

| Raw output cutoff | Payment | Loan issued | Loan repaid |
|---|---:|---:|---:|
| Elevated | 0.730 | 0.858 | 0.033 |
| Critical | 0.832 | 0.909 | 0.092 |

The low repayment cutoffs explain part of the [repayment limitation](../results/evaluation.md#repayments).

## Deployment safeguards

The ML worker compares the SHA-256 of `model.joblib` with the approved value before loading it, and stops if they differ. The model file is not published: [regenerate it](../deployment/local.md#2-regenerate-the-model) with the pinned environment.

## Methods in the application

- **Difference between live and synthetic inputs.** The largest gap between the two cumulative distributions over shared bins, from 0 to 1. For yes or no inputs, the difference in the share of “Yes”. No significance is claimed.
- **Permutation importance.** Mean loss of average precision over five shuffles of one input on the test split. Impurity importance comes from the training data and answers a different question.
- **Contributions.** Exact Shapley values, see [Event explanations](#event-explanations).

## Event explanations

- **Explained output.** The raw Random Forest output `predict_proba[:, 1]`: the mean over 300 trees of the class-weighted share of anomalous training events in the leaf that the event reaches. It is not a probability of fraud. The 0–100 score is a later ranking of this output, so contributions do not add up to the score.
- **Background population.** All normal events of the revised validation split (seed 81037) with the same operation: 1,735 payments, 273 loan originations and 870 repayments. These are the same events that calibrate the score. The baseline is their mean raw output: 0.477, 0.550 and 0.010. The operation type is equal in the event and the background, so it always contributes zero.
- **Method.** Interventional Shapley values, computed exactly and without sampling. For a set *S* of inputs, *v(S)* is the mean output when the inputs in *S* come from the event and the others from each background event in turn. The contribution of an input is its average gain in *v* over all orders of adding the inputs. For one event, one background event and one leaf, let *a* be the number of inputs for which only the event satisfies the path, and *b* the number for which only the background event does. If the path can be satisfied at all, the leaf value is added to each of the first group with weight (*a*−1)! *b*! / (*a*+*b*)! and subtracted from each of the second with weight *a*! (*b*−1)! / (*a*+*b*)!. `machine_learning/explain.py` sums this over all leaves, trees and background events.
- **Preprocessing.** The fitted preprocessing of the frozen pipeline is applied first. Scaled values, missing-value indicators and one-hot columns count as the original input they come from, so there are 11 contributions for 15 model columns.
- **Validation.** The result was compared with the definition, evaluated by calling the model for all 2¹¹ = 2,048 input sets. On a small random forest with missing values and eight background events, the two agree to 10⁻¹². On the frozen forest, with one live event of each operation and six background events, the largest difference was 5.3 × 10⁻¹⁶. With the full background, baseline plus contributions equals the raw output for all 125 live predictions, with a largest difference of 1.9 × 10⁻¹⁵. The full background was not checked by brute force.
- **Coverage.** The Explainability page and `/ml/coverage` show when the explanations were built, how many current predictions they cover, and when the first uncovered one was scored. An event is covered only if its stored inputs, score, revision and model version are exactly those explained. Every other event shows “Explanation unavailable”.
