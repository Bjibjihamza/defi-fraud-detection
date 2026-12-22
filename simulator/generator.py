"""Execute seeded test transactions on Anvil and write session and label JSONL files."""

import argparse
import json
import time
from uuid import NAMESPACE_URL, uuid5

from web3.logs import DISCARD

from simulator.local_chain import (
    CHAIN_ID,
    DATA_DIR,
    anvil_lock,
    append_jsonl,
    connect,
    identifier,
    load_deployment,
    transact,
    utc_timestamp,
    write_json,
)
from simulator.scenarios import ANOMALOUS, SCENARIOS, build_plan


def write_session(stream, tx_hash, session_id, device_id, submitted_at):
    append_jsonl(
        stream,
        {
            "schema_version": 1,
            "chain_id": CHAIN_ID,
            "tx_hash": tx_hash,
            "session_id": session_id,
            "device_id": device_id,
            "submitted_at": submitted_at,
        },
    )


def simulate(args, *, observe=None, pace_percent=100, delay_ms=0):
    with anvil_lock():
        web3 = connect()
        deployment, contracts = load_deployment(web3, args.deployment_id)
        token, platform = contracts["DemoToken"], contracts["DeFiPlatform"]
        decimals = token.functions.decimals().call()
        loan_limit = platform.functions.loanLimit().call()
        plan = build_plan(
            args.seed,
            args.scenarios,
            args.count,
            deployment["actors"],
            deployment["usual_recipients"],
            decimals,
            loan_limit,
        )
        device_ids = {
            actor: f"device-{index:02d}"
            for index, actor in enumerate(deployment["actors"], start=1)
        }
        session_ids = {
            actor: str(uuid5(NAMESPACE_URL, f"defi-simulation/{args.run_id}/{actor}"))
            for actor in device_ids
        }
        run_dir = DATA_DIR / "simulations" / args.run_id
        run_dir.mkdir(parents=True, exist_ok=False)
        block_timestamp = web3.eth.get_block("latest").timestamp
        write_json(
            run_dir / "campaign.json",
            {
                "deployment_id": args.deployment_id,
                "run_id": args.run_id,
                "seed": args.seed,
                "scenarios": args.scenarios,
                "count": args.count,
                "base_block_timestamp": block_timestamp,
                "loan_limit_raw": str(loan_limit),
                "pace_percent": pace_percent,
                "delay_ms": delay_ms,
            },
        )
        loan_ids = {}
        with (
            (run_dir / "sessions.jsonl").open("x") as sessions,
            (run_dir / "ground_truth.jsonl").open("x") as truth,
            (run_dir / "failures.jsonl").open("x") as failures,
        ):
            for index, action in enumerate(plan, start=1):
                tx_hash = None
                loan_id = loan_ids.get(action.loan_ref)
                if observe is not None:
                    observe.begin(
                        index,
                        action.operation,
                        action.actor,
                        action.recipient,
                        action.amount,
                        loan_id,
                    )

                def remember_hash(submitted_hash, position=index):
                    nonlocal tx_hash
                    tx_hash = submitted_hash
                    if observe is not None:
                        observe.submitted(position, submitted_hash)

                try:
                    if action.operation == "PAYMENT":
                        call = platform.functions.pay(action.recipient, action.amount)
                    elif action.operation == "LOAN_ISSUED":
                        call = platform.functions.requestLoan(action.amount)
                    else:
                        call = platform.functions.repay(loan_id, action.amount)

                    if index > 1 and delay_ms:
                        time.sleep(delay_ms / 1000)
                    block_timestamp += max(1, action.interval * pace_percent // 100)
                    result = web3.provider.make_request(
                        "evm_setNextBlockTimestamp", [block_timestamp]
                    )
                    if "error" in result:
                        raise RuntimeError(result["error"])
                    submitted_at = utc_timestamp()
                    receipt = transact(
                        web3,
                        call,
                        action.actor,
                        on_submitted=remember_hash,
                        on_receipt=(
                            lambda result, position=index: observe.receipt(
                                position, result
                            )
                        )
                        if observe is not None
                        else None,
                    )
                    if (
                        web3.eth.get_block(receipt.blockNumber).timestamp
                        != block_timestamp
                    ):
                        raise RuntimeError(
                            "Anvil mined the transaction at an unexpected timestamp"
                        )
                    if action.operation == "LOAN_ISSUED":
                        (log,) = platform.events.LoanIssued().process_receipt(
                            receipt, errors=DISCARD
                        )
                        loan_ids[action.loan_ref] = log.args.loanId

                    write_session(
                        sessions,
                        tx_hash,
                        session_ids[action.actor],
                        device_ids[action.actor],
                        submitted_at,
                    )
                    append_jsonl(
                        truth,
                        {
                            "schema_version": 1,
                            "chain_id": CHAIN_ID,
                            "tx_hash": tx_hash,
                            "scenario": action.scenario,
                            "expected_label": int(action.scenario in ANOMALOUS),
                        },
                    )
                except Exception as error:
                    if observe is not None:
                        observe.failure(index, error)
                    append_jsonl(
                        failures,
                        {
                            "step": index,
                            "scenario": action.scenario,
                            "operation": action.operation,
                            "tx_hash": tx_hash,
                            "error": str(error),
                        },
                    )
                    raise
        print(
            json.dumps({"run_dir": str(run_dir), "successful_transactions": len(plan)})
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployment-id", type=identifier, required=True)
    parser.add_argument("--run-id", type=identifier, required=True)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--scenarios", nargs="+", choices=SCENARIOS, default=list(SCENARIOS)
    )
    parser.add_argument(
        "--count",
        type=int,
        default=4,
        help="actions per scenario, or loan cycles for S5",
    )
    args = parser.parse_args()
    if not 1 <= args.count <= 100:
        parser.error("--count must be between 1 and 100")
    if len(set(args.scenarios)) != len(args.scenarios):
        parser.error("each scenario can be selected once per run")
    if "S4" in args.scenarios and args.count < 3:
        parser.error("S4 requires at least three distinct recipients")
    if args.count < 2 and {"S3", "S6"}.intersection(args.scenarios):
        parser.error("S3 and S6 require at least two operations")
    simulate(args)


if __name__ == "__main__":
    main()
