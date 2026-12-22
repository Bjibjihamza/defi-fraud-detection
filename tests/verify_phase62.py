"""Execute bounded Lab acceptance transactions on the configured local deployment."""

import argparse
import fcntl
import hashlib
import json
import time
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

UNIT = 10**18


def api(base, path, *, statuses=(200,), payload=None, key=None, origin=None):
    data = json.dumps(payload).encode() if payload is not None else None
    headers = (
        {"Content-Type": "application/json", "Idempotency-Key": str(key)}
        if data
        else {}
    )
    if origin:
        headers["Origin"] = origin
    try:
        reply = urlopen(Request(base + path, data=data, headers=headers), timeout=15)
    except HTTPError as error:
        reply = error
    with reply:
        status, value = reply.status, json.load(reply)
    assert status in statuses, (path, status, value)
    return status, value


def submit(base, payload, key=None):
    key = key or uuid4()
    for attempt in range(5):
        status, result = api(
            base, "/lab/runs", payload=payload, key=key, statuses=(202, 429)
        )
        if status == 202:
            return result
        time.sleep(1)
    raise AssertionError("Could not enqueue after the Lab rate limit elapsed")


def await_result(base, run, failure=None):
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        _, latest = api(base, f"/lab/runs/{run['run_id']}")
        if latest["status"] == "FAILED":
            assert failure and failure in latest["error"], latest
            return latest
        if latest["status"] == "SUCCEEDED":
            steps = latest["steps"]
            if steps and all(
                s["prediction"]
                and (
                    s["prediction"]["severity"] != "CRITICAL"
                    or s["stages"]["proof"]["state"] == "COMPLETE"
                )
                for s in steps
            ):
                assert (
                    not failure
                    and latest["successful"] == latest["planned_transactions"]
                ), latest
                for step in steps:
                    assert (
                        step["canonical"] is True
                        and step["tx_hash"]
                        and step["block_number"]
                    )
                    for name in (
                        "submitted",
                        "mined",
                        "collected",
                        "correlated",
                        "features",
                        "prediction",
                    ):
                        assert step["stages"][name]["state"] == "COMPLETE", step
                    assert (
                        step["prediction"]["model_version"]
                        == "random_forest-v2-2d1e66f40d4c"
                    )
                    if step["prediction"]["severity"] == "NORMAL":
                        assert (
                            step["alert"] is None
                            and step["stages"]["alert"]["state"] == "NOT_APPLICABLE"
                        )
                    else:
                        assert (
                            step["alert"]
                            and step["stages"]["alert"]["state"] == "COMPLETE"
                        )
                    if step["prediction"]["severity"] != "CRITICAL":
                        assert step["stages"]["proof"]["state"] == "NOT_APPLICABLE"
                return latest
        time.sleep(0.5)
    raise AssertionError(f"Run did not reach the expected state: {latest}")


def balances(base):
    _, overview = api(base, "/lab/wallets")
    assert overview["chain_id"] == 31337 and overview["token_decimals"] == 18
    assert "private_key" not in repr(overview).lower()
    return {wallet["id"]: wallet for wallet in overview["wallets"]}, overview[
        "contracts"
    ]


def parse_timestamp(value):
    # The verification CLI also runs on the WSL host's Python 3.10.
    return datetime.fromisoformat(
        value[:-1] + "+00:00" if value.endswith("Z") else value
    )


def measure(step, end):
    stages = step["stages"]
    if not stages[end]["at"]:
        return None
    return round(
        1000
        * (
            parse_timestamp(stages[end]["at"])
            - parse_timestamp(stages["submitted"]["at"])
        ).total_seconds(),
        3,
    )


def exercise(base, lock):
    _, initial = api(base, "/metrics")
    wallets, contracts = balances(base)
    actor, recipient = (
        wallets["actor-01"]["address"],
        wallets["recipient-01"]["address"],
    )
    payment = {
        "kind": "manual",
        "operation": "PAYMENT",
        "actor": actor,
        "recipient": recipient,
        "amount": "3.125",
    }
    api(
        base,
        "/lab/runs",
        payload=payment | {"amount": "0"},
        key=uuid4(),
        statuses=(422,),
    )
    api(
        base,
        "/lab/runs",
        payload=payment | {"amount": "0.0000000000000000001"},
        key=uuid4(),
        statuses=(422,),
    )
    api(
        base,
        "/lab/runs",
        payload=payment | {"recipient": contracts[0]["address"]},
        key=uuid4(),
        statuses=(422,),
    )
    api(
        base,
        "/lab/runs",
        payload=payment,
        key=uuid4(),
        origin="http://example.invalid",
        statuses=(403,),
    )
    api(
        base,
        "/lab/runs",
        payload={"kind": "campaign", "scenarios": ["S5"], "count": 9, "seed": 0},
        key=uuid4(),
        statuses=(422,),
    )
    for invalid in (
        payment | {"amount": "-1"},
        payment | {"amount": "1e3"},
        payment | {"recipient": actor},
        payment | {"actor": recipient, "recipient": actor},
        payment | {"actor": "0x" + "12" * 20},
        payment | {"loan_id": "1"},
        payment | {"gas": 1},
        {"kind": "manual", "operation": "LOAN_REPAID", "actor": actor, "amount": "1"},
        {"kind": "campaign", "scenarios": ["S4"], "count": 2, "seed": 0},
        {"kind": "campaign", "scenarios": ["S9"], "count": 3, "seed": 0},
    ):
        api(base, "/lab/runs", payload=invalid, key=uuid4(), statuses=(422,))
    api(base, "/lab/runs", payload=payment, key="not-a-uuid", statuses=(422,))

    key = uuid4()
    with lock.open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        payment_run = submit(base, payment, key)
        replay = api(base, "/lab/runs", payload=payment, key=key, statuses=(202,))[1]
        assert replay["run_id"] == payment_run["run_id"]
        api(
            base,
            "/lab/runs",
            payload=payment | {"amount": "3.126"},
            key=key,
            statuses=(409,),
        )
        api(base, "/lab/runs", payload=payment, key=uuid4(), statuses=(409,))
    outcomes = [await_result(base, payment_run)]
    after, _ = balances(base)
    assert (
        int(wallets["actor-01"]["token_balance_raw"])
        - int(after["actor-01"]["token_balance_raw"])
        == 3125 * UNIT // 1000
    )
    assert (
        int(after["recipient-01"]["token_balance_raw"])
        - int(wallets["recipient-01"]["token_balance_raw"])
        == 3125 * UNIT // 1000
    )

    def execution(payload, failure=None):
        run = await_result(base, submit(base, payload), failure)
        outcomes.append(run)
        return run["steps"][0]

    issue = execution(
        {
            "kind": "manual",
            "operation": "LOAN_ISSUED",
            "actor": actor,
            "amount": "25.125",
        }
    )
    loan_id = issue["loan_id"]
    assert loan_id

    def outstanding():
        detail = api(base, f"/lab/wallets/{actor}")[1]
        return next(
            (
                int(loan["outstanding_raw"])
                for loan in detail["loans"]
                if loan["loan_id"] == loan_id
            ),
            None,
        )

    assert outstanding() == 25125 * UNIT // 1000
    repayment = {
        "kind": "manual",
        "operation": "LOAN_REPAID",
        "actor": actor,
        "loan_id": loan_id,
    }
    for payload, reason in (
        (repayment | {"amount": "25.126"}, "exceeds the outstanding loan balance"),
        (
            repayment | {"actor": wallets["actor-02"]["address"], "amount": "1"},
            "not the borrower",
        ),
        (repayment | {"loan_id": str(2**255), "amount": "1"}, "does not exist"),
        (
            {
                "kind": "manual",
                "operation": "LOAN_ISSUED",
                "actor": actor,
                "amount": "500.000000000000000001",
            },
            "exceeds the platform loan limit",
        ),
    ):
        rejected = execution(payload, reason)
        assert rejected["state"] == "FAILED" and not rejected["tx_hash"]
    assert outstanding() == 25125 * UNIT // 1000
    execution(repayment | {"amount": "7.5"})
    assert outstanding() == 17625 * UNIT // 1000
    execution(repayment | {"amount": "17.625"})
    assert outstanding() is None

    failed = execution(payment | {"amount": "100000000"}, "insufficient DUSD")
    assert failed["state"] == "FAILED" and not failed["tx_hash"]
    failed = execution(repayment | {"amount": "1"}, "has been repaid")
    assert failed["stages"]["mined"]["state"] == "NOT_APPLICABLE"

    normal = {
        "kind": "campaign",
        "scenarios": ["S1"],
        "count": 3,
        "seed": 103,
        "pace_percent": 80,
        "delay_ms": 150,
    }
    outcomes.append(await_result(base, submit(base, normal)))
    outcomes.append(
        await_result(
            base,
            submit(
                base,
                normal | {"scenarios": ["S3", "S6"], "seed": 309, "pace_percent": 120},
            ),
        )
    )
    _, final = api(base, "/metrics")
    return report(initial, final, outcomes)


def verify_proofs(base, runs, evidence=Path("data/evidence")):
    """Check new evidence files, then a modified in-memory copy. Originals stay untouched."""

    def verify(alert_id, content):
        request = Request(
            f"{base}/proofs/{alert_id}/verify",
            data=content,
            headers={"Content-Type": "application/json"},
        )
        with urlopen(request, timeout=15) as reply:
            return json.load(reply)["status"]

    proofs = []
    for step in (step for run in runs for step in run["steps"] if step["proof"]):
        alert_id = step["alert"]["alert_id"]
        content = (evidence / f"{alert_id[2:]}.json").read_bytes()
        _, proof = api(base, f"/proofs/{alert_id}")
        proof = proof.get("proof", proof)
        digest = "0x" + hashlib.sha256(content).hexdigest()
        document = json.loads(content)
        assert digest == proof["digest"], alert_id
        assert document["tx_hash"] == step["tx_hash"] == proof["original_tx_hash"]
        assert document["risk_score"] == step["prediction"]["risk_score"]
        assert verify(alert_id, content) == "VERIFIED"
        tampered = content.replace(b'"severity":"CRITICAL"', b'"severity":"ELEVATED"')
        assert tampered != content and verify(alert_id, tampered) == "MISMATCH"
        proofs.append(
            {
                "alert_id": alert_id,
                "digest": digest,
                "tx_hash": step["tx_hash"],
                "anchor_tx_hash": proof["anchor_tx_hash"],
                "anchor_block": proof["anchor_block"],
                "gas_used": proof["gas_used"],
            }
        )
    return proofs


def report(initial, final, outcomes):
    successful = [s for run in outcomes for s in run["steps"] if s["tx_hash"]]
    assert final["transactions"] - initial["transactions"] == len(successful)
    assert final["predictions"] - initial["predictions"] == len(successful)
    return {
        "before": {
            key: initial[key]
            for key in ("transactions", "predictions", "alerts", "confirmed_proofs")
        },
        "after": {
            key: final[key]
            for key in ("transactions", "predictions", "alerts", "confirmed_proofs")
        },
        "runs": outcomes,
        "latencies_ms": [
            {
                "hash": step["tx_hash"],
                "receipt": measure(step, "mined"),
                "prediction": measure(step, "prediction"),
                "proof": measure(step, "proof"),
            }
            for step in successful
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:3000/api")
    parser.add_argument(
        "--lock", type=Path, default=Path("data/simulations/.anvil.lock")
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--api",
        default="http://127.0.0.1:8000",
        help="Direct API for evidence verification, which Sentinel does not proxy yet.",
    )
    args = parser.parse_args()
    result = exercise(args.url, args.lock)
    result["proofs"] = verify_proofs(args.api, result["runs"])
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print("Lab integration passed:", result["before"], "->", result["after"])


if __name__ == "__main__":
    main()
