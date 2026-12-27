# Smart contracts and audit proofs

## Contracts

Solidity 0.8.30 with OpenZeppelin Contracts 5.4.0, in [`blockchain/src/`](../../blockchain/src).

| Contract | Behavior |
| --- | --- |
| `DemoToken` | ERC-20 named DUSD with 18 decimals. Only accounts with `MINTER_ROLE` can mint. |
| `DeFiPlatform` | Transfers approved DUSD between wallets, accepts pool funding and issues principal-only loans. Only the borrower can repay. Partial repayments leave the loan active, and full repayment closes it. The admin can set the per-loan cap. |
| `AuditRegistry` | Allows an account with `AUDITOR_ROLE` to record one immutable proof per `bytes32` alert ID. Anyone can retrieve the event identifier digest, proof digest and issuer. |

The local deployment uses separate Anvil accounts for administration and audit, provisions three simulator wallets with 100,000 DUSD each, funds the pool with 50,000 DUSD and sets a 500 DUSD cap per loan. The simulator wallets approve the deployed platform during provisioning. All transactions use unlocked development accounts on the private Compose network.

The contracts are an academic prototype. They have not had a professional security audit.

## From alert to proof

```mermaid
sequenceDiagram
    participant M as ML worker
    participant K as Kafka
    participant A as Audit worker
    participant F as Evidence file
    participant R as AuditRegistry
    M->>K: alerts.critical
    K->>A: alert ID, event, revision
    A->>F: write exact JSON bytes once
    A->>A: SHA-256, stored in PostgreSQL
    A->>R: anchorProof(alertId, eventId, digest)
    R-->>A: receipt and ProofAnchored event
```

The evidence stays off-chain. The registry stores the alert ID, the event identifier digest, the evidence digest and the issuer. An entry cannot be replaced.

The alert ID is the lowercase, `0x`-prefixed SHA-256 of the canonical JSON array `["defi-alert-v1", event_id, model_version, revision, block_hash]`. The registry's bytes32 event identifier is SHA-256 of the UTF-8 event ID string. Both are passed to the contract as 32-byte values.

The original evidence lives in `data/evidence/<alert-id-without-0x>.json`. Encoding uses UTF-8, sorted object keys, compact separators and one trailing LF. The document contains the alert and event identities, original chain and transaction metadata, exact decimal-string token amount, score, severity, threshold, model version, feature snapshot and UTC decision timestamp. The evidence is written without overwriting an existing file, and its SHA-256 digest commits to PostgreSQL before submission.

Audit work progresses through `PENDING`, `SUBMITTED`, `CONFIRMED` or `FAILED`. After an interrupted attempt the worker checks the registry first and reconciles the transaction receipt by alert ID. Retries retain the evidence and identity. The writer records gas used, effective gas price, issuer, transaction hash, block number and block hash. It uses the dedicated unlocked Anvil auditor from the deployment manifest. The simulator and writer share a lock so an audit transaction cannot consume a block timestamp reserved by the simulator.

A retraction preserves the prediction, evidence and audit history. If a chain rollback removes an already anchored proof, `anchor_orphaned_at` identifies the historical receipt. The verifier then reports current registry availability. The local workers use a private network and Anvil development accounts. The audit service is bound to the deployment manifest. Maintain the evidence storage alongside its database records.

## Verification

A verification hashes the exact bytes again and reads the anchored digest from the chain.

| Result | Meaning |
|---|---|
| `VERIFIED` | The SHA-256 of the bytes equals the anchored digest, and the alert and event identities match |
| `MISMATCH` | The digest or an identity differs |
| `PENDING` | The proof is still queued, or its anchor lacks the required confirmations |
| `MISSING` | The registry has no entry for this alert |
| `UNAVAILABLE` | The registry could not be read, or its entry, log and receipt disagree |

“Anchor confirmed” is a stored processing state. Only a new check may say “Verified”. [`audit/verifier.py`](../../audit/verifier.py) is the only component that decides the result.

```bash
"${sentinel[@]}" run --rm --no-deps audit-worker audit.verifier data/evidence/<alert-id-without-0x>.json
```

The `sentinel` array is defined in the [local deployment guide](../deployment/local.md). `--confirmations` requires additional canonical blocks. `--compare` returns the bit difference between two files.

## What a proof establishes

- It shows that the evidence is unchanged since it was anchored.
- It does not show that the prediction is correct or that fraud occurred.
- On Anvil, one operator controls the chain, the issuer and the database, so the anchor gives no independent guarantee. Sepolia removes the control over the chain, but not over the issuer.
