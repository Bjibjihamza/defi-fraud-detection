"""Shared deployment and transaction helpers. Local Anvil is the default; Sepolia is opt-in."""

import argparse
import fcntl
import json
import os
import re
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from web3 import Web3
from web3.middleware import SignAndSendRawMiddlewareBuilder

RPC_URL = "http://anvil:8545"
CHAIN_IDS = {"anvil": 31337, "sepolia": 11155111}  # No other network is possible.
NETWORK = os.environ.get("CHAIN_NETWORK", "anvil")
CHAIN_ID = CHAIN_IDS[NETWORK]
DATA_DIR = Path("data")
# A 0.1 gwei tip gets a Sepolia transaction mined promptly. The cap bounds its cost.
FEES = (
    {}
    if NETWORK == "anvil"
    else {"maxPriorityFeePerGas": 10**8, "maxFeePerGas": 10**9}
)


def identifier(value):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", value):
        raise argparse.ArgumentTypeError(
            "use 1–64 letters, digits, hyphens or underscores"
        )
    return value


def deployment_path(deployment_id):
    return DATA_DIR / "deployments" / f"{deployment_id}.json"


@contextmanager
def anvil_lock():
    # The simulator controls the next block timestamp globally on this node.
    path = DATA_DIR / "simulations" / ".anvil.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def signing_keys():
    """Test keys from the mounted files of this process only."""
    paths = filter(None, os.environ.get("SIGNING_KEY_FILES", "").split(","))
    return [Web3().eth.account.from_key(Path(path).read_text().strip()) for path in paths]


def signing_accounts(web3):
    if NETWORK == "anvil":
        return web3.eth.accounts
    return [account.address for account in signing_keys()]


def connect_sepolia(provider):
    web3 = Web3(
        provider
        or Web3.HTTPProvider(
            os.environ["CHAIN_RPC_URL"], request_kwargs={"timeout": 20}
        )
    )
    if web3.eth.chain_id != CHAIN_ID:
        raise RuntimeError("The configured RPC is not Ethereum Sepolia")
    keys = signing_keys()
    if keys:
        web3.middleware_onion.inject(SignAndSendRawMiddlewareBuilder.build(keys), layer=0)
    return web3


def connect(provider=None):
    if NETWORK == "sepolia":
        return connect_sepolia(provider)
    if provider is None:
        provider = Web3.HTTPProvider(RPC_URL, request_kwargs={"timeout": 10})
    web3 = Web3(provider)
    if web3.eth.chain_id != CHAIN_ID or not web3.client_version.lower().startswith(
        "anvil/"
    ):
        raise RuntimeError("Phase 2 requires local Anvil on chain 31337")
    return web3


class TransactionReverted(RuntimeError):
    pass


def transact(web3, call, sender, *, on_submitted=None, on_receipt=None):
    tx_hash = call.transact({"from": sender} | FEES)
    if on_submitted is not None:
        on_submitted(Web3.to_hex(tx_hash))
    receipt = web3.eth.wait_for_transaction_receipt(
        tx_hash,
        timeout=30 if NETWORK == "anvil" else 300,
        poll_latency=0.1 if NETWORK == "anvil" else 2,
    )
    # A public RPC has many nodes. One more block lets them all see this state.
    while NETWORK != "anvil" and web3.eth.block_number <= receipt.blockNumber:
        time.sleep(2)
    if on_receipt is not None:
        on_receipt(receipt)
    if receipt.status != 1:
        raise TransactionReverted(f"Transaction reverted: {Web3.to_hex(tx_hash)}")
    return receipt


def load_deployment(web3, deployment_id):
    deployment = json.loads(deployment_path(deployment_id).read_text())
    if deployment["chain_id"] != CHAIN_ID:
        raise RuntimeError("Deployment manifest has the wrong chain ID")
    block = web3.eth.get_block(deployment["deployment_block"])
    if Web3.to_hex(block.hash) != deployment["deployment_block_hash"]:
        raise RuntimeError("Deployment manifest belongs to a different Anvil state")
    contracts = {}
    for name, info in deployment["contracts"].items():
        if not web3.eth.get_code(info["address"]):
            raise RuntimeError(f"{name} is missing from the local chain")
        contracts[name] = web3.eth.contract(address=info["address"], abi=info["abi"])
    return deployment, contracts


def utc_timestamp(timestamp=None):
    instant = (
        datetime.now(UTC)
        if timestamp is None
        else datetime.fromtimestamp(timestamp, UTC)
    )
    return instant.isoformat(timespec="seconds").replace("+00:00", "Z")


def write_json(path, data):
    # Replace only after serialization completes so readers never see partial JSON.
    temporary_path = path.with_suffix(".tmp")
    temporary_path.write_text(json.dumps(data, indent=2) + "\n")
    temporary_path.replace(path)


def append_jsonl(stream, data):
    stream.write(json.dumps(data, separators=(",", ":")) + "\n")
    stream.flush()
