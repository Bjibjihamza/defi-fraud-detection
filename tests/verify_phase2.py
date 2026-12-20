"""Verify a simulator campaign against its on-chain receipts and anchor a sample proof."""

import argparse
import hashlib
import json
from collections import Counter
from datetime import datetime, timedelta

from web3 import Web3
from web3.logs import DISCARD

from simulator.local_chain import (
    CHAIN_ID,
    DATA_DIR,
    anvil_lock,
    connect,
    identifier,
    load_deployment,
    transact,
    utc_timestamp,
    write_json,
)
from simulator.scenarios import ANOMALOUS, build_plan

EVENT_NAMES = {
    "PAYMENT": "Payment",
    "LOAN_ISSUED": "LoanIssued",
    "LOAN_REPAID": "LoanRepaid",
}
SESSION_FIELDS = {
    "schema_version",
    "chain_id",
    "tx_hash",
    "session_id",
    "device_id",
    "submitted_at",
}


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def verify_transactions(web3, deployment, contracts, run_dir):
    campaign = json.loads((run_dir / "campaign.json").read_text())
    sessions = read_jsonl(run_dir / "sessions.jsonl")
    truth = read_jsonl(run_dir / "ground_truth.jsonl")
    assert not (run_dir / "failures.jsonl").stat().st_size, (
        "Campaign contains failed transactions"
    )
    token, platform = contracts["DemoToken"], contracts["DeFiPlatform"]
    plan = build_plan(
        campaign["seed"],
        campaign["scenarios"],
        campaign["count"],
        deployment["actors"],
        deployment["usual_recipients"],
        token.functions.decimals().call(),
        int(campaign["loan_limit_raw"]),
    )
    assert len(plan) == len(sessions) == len(truth)
    assert len({row["tx_hash"] for row in sessions}) == len(sessions)

    def balance(account, block):
        return token.functions.balanceOf(account).call(block_identifier=block)

    setup_block = deployment["deployment_block"]
    assert balance(platform.address, setup_block) == int(deployment["initial_pool_raw"])
    for actor in deployment["actors"]:
        assert balance(actor, setup_block) == int(
            deployment["initial_wallet_balance_raw"]
        )

    loan_ids = {}
    loan_states = {}
    result = []
    expected_timestamp = campaign["base_block_timestamp"]
    event_decoders = [getattr(platform.events, name)() for name in EVENT_NAMES.values()]
    for action, session, label in zip(plan, sessions, truth, strict=True):
        tx_hash = session["tx_hash"]
        assert set(session) == SESSION_FIELDS
        assert session["schema_version"] == 1 and session["chain_id"] == CHAIN_ID
        assert session["session_id"] and session["device_id"]
        assert datetime.fromisoformat(session["submitted_at"]).utcoffset() == timedelta(
            0
        )
        assert label == {
            "schema_version": 1,
            "chain_id": CHAIN_ID,
            "tx_hash": tx_hash,
            "scenario": action.scenario,
            "expected_label": int(action.scenario in ANOMALOUS),
        }
        receipt = web3.eth.get_transaction_receipt(tx_hash)
        assert receipt.status == 1 and Web3.to_hex(receipt.transactionHash) == tx_hash
        assert receipt["from"] == action.actor and receipt.to == platform.address
        block_number = receipt.blockNumber
        block = web3.eth.get_block(block_number)
        expected_timestamp += action.interval
        assert block.timestamp == expected_timestamp and block.hash == receipt.blockHash
        (log,) = [
            log
            for decoder in event_decoders
            for log in decoder.process_receipt(receipt, errors=DISCARD)
        ]
        args = log.args
        assert (
            log.address == platform.address
            and log.event == EVENT_NAMES[action.operation]
        )
        assert args.actor == action.actor and args.amount == action.amount

        actor_delta = -action.amount
        pool_delta = 0
        loan_id = None
        remaining_debt = None
        if action.operation == "PAYMENT":
            assert (
                set(args) == {"actor", "recipient", "amount"}
                and args.recipient == action.recipient
            )
            assert (
                balance(args.recipient, block_number)
                - balance(args.recipient, block_number - 1)
                == action.amount
            )
        elif action.operation == "LOAN_ISSUED":
            assert set(args) == {"actor", "loanId", "amount"}
            loan_id = args.loanId
            assert loan_id not in loan_states
            loan_ids[action.loan_ref] = loan_id
            loan_states[loan_id] = (action.amount, action.amount)
            actor_delta = action.amount
            pool_delta = -action.amount
        else:
            assert set(args) == {"actor", "loanId", "amount", "remainingDebt"}
            loan_id = loan_ids[action.loan_ref]
            principal, previous_debt = loan_states[loan_id]
            remaining_debt = previous_debt - action.amount
            loan_states[loan_id] = (principal, remaining_debt)
            assert args.loanId == loan_id and args.remainingDebt == remaining_debt
            pool_delta = action.amount

        assert (
            balance(action.actor, block_number)
            - balance(action.actor, block_number - 1)
            == actor_delta
        )
        assert (
            balance(platform.address, block_number)
            - balance(platform.address, block_number - 1)
            == pool_delta
        )
        if loan_id is not None:
            principal, debt = loan_states[loan_id]
            expected_status = 0 if debt else 1
            borrower, actual_principal, actual_debt, status = (
                platform.functions.getLoan(loan_id).call(block_identifier=block_number)
            )
            assert (borrower, actual_principal, actual_debt, status) == (
                action.actor,
                principal,
                debt,
                expected_status,
            )

        event = {
            "schema_version": 1,
            "chain_id": CHAIN_ID,
            "tx_hash": tx_hash,
            "log_index": log.logIndex,
            "block_number": block_number,
            "block_hash": Web3.to_hex(block.hash),
            "block_timestamp": utc_timestamp(block.timestamp),
            "contract_address": platform.address,
            "operation": action.operation,
            "actor": action.actor,
            "recipient": action.recipient,
            "amount_raw": str(action.amount),
            "loan_id": loan_id,
        }
        if remaining_debt is not None:
            event["remaining_debt_raw"] = str(remaining_debt)
        result.append(event)
    return result


def verify_sample_proof(web3, registry, auditor, run_dir, event):
    event_id = f"{event['chain_id']}:{event['tx_hash']}:{event['log_index']}"
    event_digest = hashlib.sha256(event_id.encode()).digest()
    alert_id = hashlib.sha256(f"phase2/{run_dir.name}/{event_id}".encode()).digest()
    sample = {
        "alert_id": Web3.to_hex(alert_id),
        "event_id": event_id,
        "chain_id": CHAIN_ID,
        "tx_hash": event["tx_hash"],
        "log_index": event["log_index"],
    }
    sample_path = run_dir / "sample_proof.json"
    write_json(sample_path, sample)
    original_bytes = sample_path.read_bytes()
    digest = hashlib.sha256(original_bytes).digest()
    existing_logs = registry.events.ProofAnchored().get_logs(
        from_block=event["block_number"], argument_filters={"alertId": alert_id}
    )
    if existing_logs:
        (existing,) = existing_logs
        receipt = web3.eth.get_transaction_receipt(existing.transactionHash)
    else:
        receipt = transact(
            web3,
            registry.functions.anchorProof(alert_id, event_digest, digest),
            auditor,
        )

    (log,) = registry.events.ProofAnchored().process_receipt(receipt)
    assert receipt.status == 1 and log.address == registry.address
    assert dict(log.args) == {
        "alertId": alert_id,
        "eventId": event_digest,
        "digest": digest,
        "issuer": auditor,
    }
    stored_event, stored_digest, stored_issuer = registry.functions.getProof(
        alert_id
    ).call()
    assert (stored_event, stored_digest, stored_issuer) == (
        event_digest,
        digest,
        auditor,
    )
    assert hashlib.sha256(original_bytes + b" ").digest() != stored_digest
    return {
        "event": "ProofAnchored",
        "tx_hash": Web3.to_hex(receipt.transactionHash),
        "alert_id": Web3.to_hex(alert_id),
        "digest": Web3.to_hex(digest),
        "issuer": auditor,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", type=identifier, required=True)
    args = parser.parse_args()
    run_dir = DATA_DIR / "simulations" / args.run_id
    with anvil_lock():
        web3 = connect()
        campaign = json.loads((run_dir / "campaign.json").read_text())
        deployment, contracts = load_deployment(web3, campaign["deployment_id"])
        events = verify_transactions(web3, deployment, contracts, run_dir)
        proof = verify_sample_proof(
            web3, contracts["AuditRegistry"], deployment["auditor"], run_dir, events[0]
        )
        report = {
            "run_id": args.run_id,
            "scenario_counts": dict(
                Counter(
                    row["scenario"]
                    for row in read_jsonl(run_dir / "ground_truth.jsonl")
                )
            ),
            "event_counts": dict(
                Counter(EVENT_NAMES[event["operation"]] for event in events)
            ),
            "contracts": {
                name: info["address"] for name, info in deployment["contracts"].items()
            },
            "audit_proof": proof,
            "events": events,
        }
        report_path = run_dir / "verification.json"
        write_json(report_path, report)
    print(
        json.dumps(
            {key: value for key, value in report.items() if key != "events"}, indent=2
        )
    )


if __name__ == "__main__":
    main()
