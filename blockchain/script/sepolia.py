"""Prepare, deploy and demonstrate DeFi Sentinel on Ethereum Sepolia. Test ETH only.

  wallets   create two test wallets in secrets/sepolia (existing files are kept)
  check     show network, balances and estimated cost; sends nothing
  deploy    broadcast the contracts and their setup
  demo      broadcast one payment, one loan and its repayment, once
"""

import argparse
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from eth_account import Account
from web3 import Web3

from blockchain.script.deploy_local import TOKEN_UNIT, deploy
from simulator.local_chain import (
    DATA_DIR,
    FEES,
    NETWORK,
    append_jsonl,
    connect,
    deployment_path,
    load_deployment,
    signing_keys,
    transact,
    write_json,
)

DEPLOYMENT = "sepolia"
AUDITOR_WEI = 2 * 10**15  # Pays the audit anchors.
GAS_TOTAL = 17_000_000  # Rehearsed total of 15.3 million, rounded up.


def wallets():
    folder = Path("secrets/sepolia")
    folder.mkdir(parents=True, exist_ok=True)
    folder.chmod(0o700)
    for name in ("simulator", "audit"):
        path = folder / f"{name}.key"
        if not path.exists():
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
                stream.write(Account.create().key.to_0x_hex())
        print(f"{name}: {Account.from_key(path.read_text().strip()).address}")


def accounts():
    simulator, auditor = signing_keys()
    return simulator.address, auditor.address


def check(web3):
    simulator, auditor = accounts()
    price = web3.eth.get_block("latest").baseFeePerGas * 2 + FEES["maxPriorityFeePerGas"]
    needed = GAS_TOTAL * price + AUDITOR_WEI
    print(json.dumps({
        "chain_id": web3.eth.chain_id, "latest_block": web3.eth.block_number,
        "simulator": simulator, "simulator_eth": str(Web3.from_wei(web3.eth.get_balance(simulator), "ether")),
        "auditor": auditor, "auditor_eth": str(Web3.from_wei(web3.eth.get_balance(auditor), "ether")),
        "max_fee_wei": price, "needed_eth": str(Web3.from_wei(needed, "ether")),
        "funded": web3.eth.get_balance(simulator) >= needed,
    }, indent=1))  # fmt: skip


def roles(web3):
    simulator, auditor = accounts()
    if web3.eth.get_balance(auditor) < AUDITOR_WEI:
        class Funding:  # A plain transfer with the interface of a contract call.
            def transact(self, options):
                return web3.eth.send_transaction(options | {"to": auditor, "value": AUDITOR_WEI})

        transact(web3, Funding(), simulator)
    return simulator, auditor, [simulator], [auditor]


def demo(web3):
    manifest, contracts = load_deployment(web3, DEPLOYMENT)
    platform, actor = contracts["DeFiPlatform"], manifest["actors"][0]
    folder = DATA_DIR / "simulations" / "sepolia-demo"
    folder.mkdir(parents=True)  # Fails if the demonstration already ran.
    write_json(folder / "campaign.json", {"deployment_id": DEPLOYMENT, "run_id": folder.name, "kind": "manual"})
    session, done, loan_id = str(uuid4()), [], None
    for operation in ("Payment", "LoanIssued", "LoanRepaid"):
        call = {
            "Payment": lambda: platform.functions.pay(manifest["usual_recipients"][0], 25 * TOKEN_UNIT // 2),
            "LoanIssued": lambda: platform.functions.requestLoan(60 * TOKEN_UNIT),
            "LoanRepaid": lambda: platform.functions.repay(loan_id, 60 * TOKEN_UNIT),
        }[operation]()  # fmt: skip
        submitted = datetime.now(UTC).isoformat().replace("+00:00", "Z")

        def sent(tx_hash, operation=operation, submitted=submitted):
            print(operation, tx_hash, flush=True)
            with (folder / "sessions.jsonl").open("a") as stream:
                append_jsonl(stream, {"schema_version": 1, "chain_id": manifest["chain_id"], "tx_hash": tx_hash,
                                      "session_id": session, "device_id": "device-sepolia", "submitted_at": submitted})  # fmt: skip

        receipt = transact(web3, call, actor, on_submitted=sent)
        (event,) = getattr(platform.events, operation)().get_logs(
            from_block=receipt.blockNumber, to_block=receipt.blockNumber, argument_filters={"actor": actor})  # fmt: skip
        loan_id = event.args.get("loanId", loan_id)
        done.append({"operation": operation, "tx_hash": Web3.to_hex(receipt.transactionHash), "submitted_at": submitted,
                     "receipt": json.loads(Web3.to_json(receipt))})  # fmt: skip
        write_json(DATA_DIR / "demo.json", done)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("wallets", "check", "deploy", "demo"))
    command = parser.parse_args().command
    if command == "wallets":
        return wallets()
    if NETWORK != "sepolia":
        parser.error("CHAIN_NETWORK must be sepolia")
    if command == "deploy":
        if deployment_path(DEPLOYMENT).exists():
            parser.error("Sepolia is already deployed")
        deploy(DEPLOYMENT, roles)
    else:
        {"check": check, "demo": demo}[command](connect())


if __name__ == "__main__":
    main()
