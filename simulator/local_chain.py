"""Shared deployment and transaction helpers for the private Anvil network."""

import argparse
import fcntl
import json
import re
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from web3 import Web3

RPC_URL = "http://anvil:8545"
CHAIN_ID = 31337
DATA_DIR = Path("data")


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


def connect(provider=None):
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
    tx_hash = call.transact({"from": sender})
    if on_submitted is not None:
        on_submitted(Web3.to_hex(tx_hash))
    receipt = web3.eth.wait_for_transaction_receipt(
        tx_hash, timeout=30, poll_latency=0.1
    )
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
