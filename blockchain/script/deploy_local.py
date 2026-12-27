"""Deploy and provision test contracts from the pinned Foundry artifacts."""

import argparse
import json
from pathlib import Path

from web3 import Web3

from simulator.local_chain import (
    CHAIN_ID,
    anvil_lock,
    connect,
    deployment_path,
    identifier,
    transact,
    write_json,
)

TOKEN_UNIT = 10**18
LOAN_LIMIT = 500 * TOKEN_UNIT
POOL_BALANCE = 50_000 * TOKEN_UNIT
WALLET_BALANCE = 100_000 * TOKEN_UNIT
CONTRACT_NAMES = ("DemoToken", "DeFiPlatform", "AuditRegistry")


def anvil_roles(web3):
    admin, auditor, *wallets = web3.eth.accounts[:7]
    if len(wallets) != 5:
        raise RuntimeError(
            "Deployment requires seven unlocked Anvil development accounts"
        )
    return admin, auditor, wallets[:3], wallets[3:]


def deploy(deployment_id, roles=anvil_roles):
    path = deployment_path(deployment_id)
    with anvil_lock():
        if path.exists():
            raise FileExistsError(f"{path} already exists. Choose a new deployment ID.")
        path.parent.mkdir(parents=True, exist_ok=True)
        artifacts = {
            name: json.loads(Path(f"blockchain/out/{name}.sol/{name}.json").read_text())
            for name in CONTRACT_NAMES
        }
        web3 = connect()
        admin, auditor, actors, usual_recipients = roles(web3)

        def create(name, *constructor_args):
            artifact = artifacts[name]
            factory = web3.eth.contract(
                abi=artifact["abi"], bytecode=artifact["bytecode"]["object"]
            )
            receipt = transact(web3, factory.constructor(*constructor_args), admin)
            info = {
                "address": receipt.contractAddress,
                "abi": artifact["abi"],
                "tx_hash": Web3.to_hex(receipt.transactionHash),
                "block_number": receipt.blockNumber,
            }
            return web3.eth.contract(address=info["address"], abi=info["abi"]), info

        token, token_info = create("DemoToken", admin, admin)
        platform, platform_info = create(
            "DeFiPlatform", token.address, admin, LOAN_LIMIT
        )
        registry, registry_info = create("AuditRegistry", admin, auditor)

        setup_tx_hashes = []
        for sender, function in (
            (admin, token.functions.mint(admin, POOL_BALANCE)),
            (admin, token.functions.approve(platform.address, POOL_BALANCE)),
            (admin, platform.functions.fundPool(POOL_BALANCE)),
        ):
            receipt = transact(web3, function, sender)
            setup_tx_hashes.append(Web3.to_hex(receipt.transactionHash))
        for actor in actors:
            receipt = transact(web3, token.functions.mint(actor, WALLET_BALANCE), admin)
            setup_tx_hashes.append(Web3.to_hex(receipt.transactionHash))
            receipt = transact(
                web3, token.functions.approve(platform.address, 2**256 - 1), actor
            )
            setup_tx_hashes.append(Web3.to_hex(receipt.transactionHash))

        write_json(
            path,
            {
                "schema_version": 1,
                "deployment_id": deployment_id,
                "chain_id": CHAIN_ID,
                "deployment_block": receipt.blockNumber,
                "deployment_block_hash": Web3.to_hex(receipt.blockHash),
                "start_block": platform_info["block_number"],
                "contracts": {
                    "DemoToken": token_info,
                    "DeFiPlatform": platform_info,
                    "AuditRegistry": registry_info,
                },
                "admin": admin,
                "auditor": auditor,
                "actors": actors,
                "usual_recipients": usual_recipients,
                "loan_limit_raw": str(LOAN_LIMIT),
                "initial_pool_raw": str(POOL_BALANCE),
                "initial_wallet_balance_raw": str(WALLET_BALANCE),
                "setup_tx_hashes": setup_tx_hashes,
            },
        )
        print(
            json.dumps(
                {
                    "manifest": str(path),
                    "DemoToken": token.address,
                    "DeFiPlatform": platform.address,
                    "AuditRegistry": registry.address,
                }
            )
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployment-id", type=identifier, required=True)
    args = parser.parse_args()
    deploy(args.deployment_id)


if __name__ == "__main__":
    main()
