# Demonstration guide

About 7 minutes. Start the stack, open <http://127.0.0.1:3000>, and check that the Overview shows “Dependencies reachable”. Step 2 submits real transactions on the local chain, which stay in the history. Without them, use the recorded examples below.

| # | Time | Do this | Say this |
|---|---:|---|---|
| 1 | 45 s | **Live Overview.** Point at the counts, the score distribution and the infrastructure panel. | On-chain events and off-chain sessions are joined, scored by a frozen model, and critical alerts are anchored on the chain. |
| 2 | 60 s | **DeFi Transaction Lab.** In “Manual operation”, choose Payment, `actor-02`, `recipient-01`, 12.5 and submit. Optionally issue a loan of 60. | These are real transactions through the Solidity contract. Submission takes about 5 seconds to start. |
| 3 | 45 s | Stay in **Execution tracker**. | Receipt, event, session, 11 inputs, prediction, alert and proof, each with its stored time. |
| 4 | 45 s | Click **Show in graph**. Clear the filters to see all wallets. | The arrow follows the money. Color is severity, line style is the operation. |
| 5 | 60 s | Click **Investigate transaction**, then **Model inputs**. | These are the exact stored inputs. For recorded examples, contributions are shown too. The score is an indicator, not a verdict. |
| 6 | 45 s | Open recorded example B, then **Alert and proof** → **Verify evidence in Blockchain Audit** → **Verify original**. | The operation and the anchor are two transactions. The digest is read from the chain. |
| 7 | 60 s | Click **Try to tamper with a copy** → **Change one amount digit** → **Verify modified copy**, then **Restore original** and verify again. | One digit changes about half of the 256 bits. Only a browser copy changes; nothing is stored. |
| 8 | 60 s | **Machine Learning & Data Quality** → **Evaluation**, then **Distribution shift** → **Loans repaid**. | Synthetic recall is only 32.12% and 18.14%. Every live repayment is flagged, because live timing differs from the training data. |
| 9 | 45 s | **Infrastructure Monitoring.** Select “ML inference”, then open **Streaming**. | The graph shows declared connections and stored progress. It has no Docker access and no controls. |

**Recorded examples.** Paste a hash into “Transaction hash” in the Investigation Center, then click **Investigate**.

| | Operation | Score | Transaction |
|---|---|---|---|
| A | Payment, 3.25 DUSD, block 261 | Normal | `0xb1acf7295884be7c6992c47bd9d75094d5b302c151e59e2cad2485533ac3b149` |
| B | Loan issued, 184 DUSD, block 258, anchor in block 260 | 100.0 Critical | `0x48b3307fd7a1132a489ebf8a096275b64e86abe0226023a71f9e5418b94024fe` |
| C | Loan repaid, 12.5 DUSD, block 263, anchor in block 264 | Critical (known shift) | `0x421dbe599e452beef08f02af74e8a03dbc8e2c45d3ecf314e597fba23d3211d8` |

**If something fails**

- *The Lab is slow or the submission fails.* Do not submit again: open the run under “Recent runs”. If it does not finish, continue with example B. Its recorded steps are at “Open in the Lab” in the graph.
- *The new payment is normal.* That is expected, and it has no proof. Continue with example B. Never raise amounts to force an alert.
- *“Explanation unavailable”.* Explanations are built offline. New events have none until the report is rebuilt. Use example B.
- *A page shows “Unavailable”.* Open Infrastructure Monitoring to see which check failed. All other steps still work on stored records.
- *These hashes exist only in this deployment.* On a new installation, run a small Lab campaign first and pick examples from the Investigation Center.
