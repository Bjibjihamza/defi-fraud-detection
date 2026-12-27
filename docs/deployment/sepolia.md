# Ethereum Sepolia deployment

The same contracts and pipeline also run on the public test network Ethereum Sepolia (chain 11155111). Local Anvil stays the default. Test ETH has no market value, and the code refuses every other public network, including mainnet.

The deployment is a recorded demonstration. It is stopped, its data is kept locally, and its transactions remain on the public chain.

## Isolation and keys

- `infrastructure/compose.sepolia.yml` is a separate Compose project, `defi-sepolia`. It has its own Kafka, PostgreSQL volume (schema `defi_sepolia`), networks and image, and publishes no port. Its files are in `data/sepolia/`, which Git ignores.
- `CHAIN_NETWORK=sepolia` selects the network in `simulator/local_chain.py`. Without it, everything uses Anvil.
- Two test keys are in `secrets/sepolia/`, which Git ignores. The audit worker can read only `audit.key`. Only the manual `operator` service reads both.
- The default RPC is public and needs no account. Set `SEPOLIA_RPC_URL` in `.env` to use another one.
- Events and proofs need two further blocks. Model, thresholds and features are the same frozen files.

## Contracts and transactions

Deployed on 23 December 2026.

| Contract | Address |
|---|---|
| DemoToken | [`0x72050406fa1dF7EE7b56cA1FBea103aE172a4864`](https://sepolia.etherscan.io/address/0x72050406fa1dF7EE7b56cA1FBea103aE172a4864) |
| DeFiPlatform | [`0x5EA040988dC76652d0068c60E4c7c6A52dF179Fe`](https://sepolia.etherscan.io/address/0x5EA040988dC76652d0068c60E4c7c6A52dF179Fe) |
| AuditRegistry | [`0xD2A8D9398e53DddF8D2c43D81eE0B91f462571bc`](https://sepolia.etherscan.io/address/0xD2A8D9398e53DddF8D2c43D81eE0B91f462571bc) |

All 13 transactions succeeded. They used 16,435,484 gas and cost 0.00164 test ETH.

| # | Step | Transaction | Block | Gas |
|---:|---|---|---:|---:|
| 1 | Fund the audit wallet | [`0x2aa45f3b…6131ce`](https://sepolia.etherscan.io/tx/0x2aa45f3bd9b9fdd103a67737af7e1ef3b1cec2412b7dbc275ec1c442276131ce) | 12397596 | 204,600 |
| 2 | Deploy DemoToken | [`0x2727d985…5b6d9c`](https://sepolia.etherscan.io/tx/0x2727d985433977a92467ac9a521e578e63c1d573d708e1ba4ae8c2c5165b6d9c) | 12397598 | 5,089,701 |
| 3 | Deploy DeFiPlatform | [`0xfd584a46…b2eab0`](https://sepolia.etherscan.io/tx/0xfd584a461fd8450bf2691532cc6087733e8faf35b43f0c9c848fb35388b2eab0) | 12397600 | 6,270,410 |
| 4 | Deploy AuditRegistry | [`0x1b3bb3da…ed1732`](https://sepolia.etherscan.io/tx/0x1b3bb3dacabc88215aff2a7d4b3e79849f0ed203b33d486d2372dd18f1ed1732) | 12397602 | 3,023,027 |
| 5 | Mint pool DUSD | [`0x7466ef5b…bfbda2`](https://sepolia.etherscan.io/tx/0x7466ef5bb9f1f44946f2580b96d41abb3d94477c3937734530162be14fbfbda2) | 12397604 | 240,908 |
| 6 | Approve pool DUSD | [`0xc4ec9189…c1631b`](https://sepolia.etherscan.io/tx/0xc4ec91894ec8b8d6dfe118e89283711019a997027fd23ad7f4c9f8b697c1631b) | 12397606 | 128,340 |
| 7 | Fund the loan pool | [`0xb2d7b2a0…58c124`](https://sepolia.etherscan.io/tx/0xb2d7b2a09baccc6d5af509a9b36bcd4f5fbb7e70df5dcc118eb32249ee58c124) | 12397608 | 137,655 |
| 8 | Mint wallet DUSD | [`0x50e8c7f9…573a3f`](https://sepolia.etherscan.io/tx/0x50e8c7f99e0c0aafd5d68a0d9b1e633f381ed4ff7240528b54ac93666a573a3f) | 12397610 | 142,988 |
| 9 | Approve the platform | [`0x674429ea…a8fb47`](https://sepolia.etherscan.io/tx/0x674429ea8003853bcb82c420e23d56ea59d83598afa1acc33902d1dd6da8fb47) | 12397612 | 128,628 |
| 10 | Payment, 12.5 DUSD | [`0xee6a1b55…b33a40`](https://sepolia.etherscan.io/tx/0xee6a1b555c04a3d251e9ce9b945b7f27f19b7775083d70fc38669893b4b33a40) | 12397616 | 151,451 |
| 11 | Loan issued, 60 DUSD | [`0xfd9d3621…9bd685`](https://sepolia.etherscan.io/tx/0xfd9d3621b63d83cf302f0d0190f68991c6a4dabae660c9a339de82da6d9bd685) | 12397618 | 398,654 |
| 12 | Loan repaid, 60 DUSD | [`0xe33ec7e4…75c3db`](https://sepolia.etherscan.io/tx/0xe33ec7e4c331553dd30dca310a8d15092d5d59a5975daca58e3c7e5ca375c3db) | 12397620 | 166,871 |
| 13 | Anchor the proof | [`0x59163332…a2ad70`](https://sepolia.etherscan.io/tx/0x591633328fce9e7cc26c2bf2f1e78db75f8ad88e23d9da32727a9f1de4a2ad70) | 12397623 | 352,251 |

## Detection and proof

| Operation | Score | Severity |
|---|---:|---|
| Payment | 49.1 | Normal |
| Loan issued | 85.3 | Normal |
| Loan repaid | 100.0 | Critical |

- **Alert** `0xf280f72599832e93c4ca93ed28126b23b373d7e80ddeb4c23c912a58fee0dfe2`, the only one.
- **Digest** `0x7768b05fb7d501ca2fdd29ccf0a9c14430f4115bf002b5151dbb95389e0ac2f3`, anchored in block 12397623. The proof was confirmed 37 seconds after the alert reached the audit worker, including two further blocks.
- **Verification** through another RPC provider than the one used for anchoring: `VERIFIED`. A copy with one changed digit: `MISMATCH`. `cast call getProof` returns the same digest without project code.
- **Trace.** `verify_phase68` matched receipt, Solidity event, Kafka records, session, features, score, alert and proof for all three operations.

The critical alert is genuine output of the unchanged model, but it is not evidence of fraud. It is the [known repayment limitation](../results/evaluation.md#repayments): the model flags live repayments routinely.

## Reproduce

> `operator deploy` and `operator demo` broadcast to a public network. Use dedicated test keys only, and never send real ETH.

```bash
sepolia=(docker compose --project-directory . -f infrastructure/compose.sepolia.yml)
mkdir -p data/sepolia secrets/sepolia
"${sepolia[@]}" build init          # needs the Foundry artifacts in blockchain/out
docker run --rm --network none -u "$(id -u):$(id -g)" -v "$PWD/blockchain/script:/workspace/blockchain/script:ro" \
  -v "$PWD/secrets:/workspace/secrets" defi-fraud-sepolia:local blockchain.script.sepolia wallets
```

Request free Sepolia ETH for the `simulator` address, for example from the [Google Cloud faucet](https://cloud.google.com/application/web3/faucet/ethereum/sepolia). Setup needs about 0.004. Never send real ETH.

```bash
"${sepolia[@]}" run --rm --no-deps operator check     # balances and cost, sends nothing
"${sepolia[@]}" run --rm --no-deps operator deploy    # broadcasts 9 transactions, about 5 minutes
"${sepolia[@]}" up -d
"${sepolia[@]}" run --rm --no-deps operator demo      # broadcasts 3 transactions, once
"${sepolia[@]}" stop                                  # keeps all data
```

`deploy` and `demo` refuse to run a second time. Verify saved evidence against the public chain, here through a second RPC provider:

```bash
SEPOLIA_RPC_URL=https://sepolia.drpc.org "${sepolia[@]}" run --rm --no-deps init \
  audit.verifier data/evidence/f280f72599832e93c4ca93ed28126b23b373d7e80ddeb4c23c912a58fee0dfe2.json --confirmations 2
```

## Limitations

- The demonstration has three operations. The specification mentions several dozen as a target volume. Its acceptance criterion (one payment, one loan cycle, one alert proof) is met.
- DeFi Sentinel shows only the local chain. Use the explorer links for Sepolia.
- The contract source is not verified on the explorers, so they show event data as raw hexadecimal values.
- Sepolia needs about 3.4 times more gas than local Anvil. The audit worker therefore estimates its gas limit there.
- The payment recipient is the audit wallet, so that only two wallets are needed.
- No chain reorganization occurred. Public RPC providers may limit requests or stop their service.
- Screenshots, receipts and evidence are in `data/sepolia/` on the machine that ran the deployment, not in the repository.
