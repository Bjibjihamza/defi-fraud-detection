"""Verify the running Phase 6 API using persisted data and original evidence bytes."""

import argparse
import hashlib
import json
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def call(base, path, expected=200, payload=None, raw=None, content_type=None):
    if payload is not None:
        raw, content_type = json.dumps(payload).encode(), "application/json"
    request = Request(
        base + path,
        data=raw,
        headers={"Content-Type": content_type} if content_type else {},
    )
    try:
        response = urlopen(request, timeout=20)
    except HTTPError as error:
        response = error
    with response:
        status, data = response.status, json.load(response)
    assert status == expected, (path, expected, status, data)
    return data


def check_api(base, evidence_dir, expected_predictions, expected_proofs):
    health = call(base, "/health")
    assert health["status"] == "UP" and health["network"]["chain_id"] == 31337
    assert all(value["status"] == "UP" for value in health["services"].values())
    assert set(health["kafka_lag"]) == {"enricher", "ml-worker", "audit-worker"}
    metrics = call(base, "/metrics")
    if expected_predictions is not None:
        assert metrics["predictions"] == expected_predictions, metrics
    if expected_proofs is not None:
        assert metrics["confirmed_proofs"] == expected_proofs, metrics
    assert sum(metrics["operations"].values()) == metrics["transactions"]
    assert sum(metrics["severities"].values()) == metrics["predictions"]

    first = call(base, "/transactions?limit=2")
    second = call(base, "/transactions?limit=2&offset=2")
    assert first["total"] == second["total"] == metrics["transactions"]
    assert all(
        a["event_id"] != b["event_id"] for a in first["items"] for b in second["items"]
    )
    payments = call(base, "/transactions?operation=PAYMENT&chain_id=31337&limit=100")
    assert payments["total"] == metrics["operations"]["PAYMENT"]
    tx = next(row for row in payments["items"] if row["severity"] is not None)
    event = tx["event_id"]
    assert isinstance(tx["amount_raw"], str) and int(tx["amount_raw"]) > 0
    assert tx["block_timestamp"].endswith("Z")
    wallet = call(base, f"/transactions?wallet={tx['actor']}&tx_hash={tx['tx_hash']}")
    assert event in {row["event_id"] for row in wallet["items"]}
    assert call(base, "/transactions?chain_id=1")["total"] == 0
    assert call(base, "/transactions?start=2099-01-01T00:00:00Z")["total"] == 0
    detail = call(base, f"/transactions/{event}?revision={tx['revision']}")
    history = call(base, f"/transactions/{event}/predictions?limit=1")
    assert detail["transaction"]["amount_raw"] == tx["amount_raw"]
    assert detail["features"] == history["items"][0]["features"]
    assert history["items"][0]["model_version"] == "random_forest-v2-2d1e66f40d4c"
    assert history["items"][0]["severity"] == tx["severity"]

    alerts = call(base, "/alerts?severity=CRITICAL&status=active")
    assert alerts["total"] == metrics["severities"]["CRITICAL"]
    proofs = call(base, "/proofs?status=CONFIRMED&scope=canonical")
    assert proofs["total"] == metrics["confirmed_proofs"]
    sample = next(
        row
        for row in proofs["items"]
        if (evidence_dir / f"{row['alert_id'][2:]}.json").is_file()
    )
    alert = sample["alert_id"]
    original = (evidence_dir / f"{alert[2:]}.json").read_bytes()
    proof = call(base, f"/proofs/{alert}")
    assert proof == sample
    assert proof["digest"] == "0x" + hashlib.sha256(original).hexdigest()
    assert int(proof["gas_cost_wei"]) == proof["gas_used"] * int(
        proof["effective_gas_price"]
    )
    details = call(base, f"/alerts/{alert}")
    assert details["transaction"]["tx_hash"] == proof["original_tx_hash"]
    assert details["prediction"]["severity"] == "CRITICAL"
    assert details["proof"] == proof
    path = f"/proofs/{alert}/verify"
    verified = call(base, path, raw=original, content_type="application/json")
    assert (
        verified["status"] == "VERIFIED"
        and verified["registry_digest"] == proof["digest"]
    )
    assert verified["anchor_tx_hash"] == proof["anchor_tx_hash"]
    modified = call(
        base, path, raw=original + b" ", content_type="application/octet-stream"
    )
    assert (
        modified["status"] == "MISMATCH"
        and modified["file_digest"] != verified["file_digest"]
    )
    absent = "0x" + "00" * 32
    assert (
        call(
            base,
            f"/proofs/{absent}/verify",
            raw=original,
            content_type="application/json",
        )["status"]
        == "MISSING"
    )

    for path in (
        "/transactions?limit=0",
        "/transactions?limit=101",
        "/transactions?offset=-1",
        "/transactions?wallet=invalid",
        "/transactions?operation=INVALID",
        "/transactions?start=2026-01-01T00:00:00",
        "/transactions?start=2026-02-01T00:00:00Z&end=2026-01-01T00:00:00Z",
        "/alerts?severity=NORMAL",
        "/simulations/not-a-uuid",
    ):
        call(base, path, 422)
    call(base, f"/transactions/31337:{absent}:0", 404)
    call(base, f"/alerts/{absent}", 404)
    call(base, f"/proofs/{absent}", 404)
    call(base, "/simulations/00000000-0000-0000-0000-000000000000", 404)
    call(base, "/simulations", 422, payload={"scenario": "unknown"})
    call(base, "/simulations", 422, payload={"scenario": "S1", "count": 100})
    call(
        base,
        f"/proofs/{alert}/verify",
        413,
        raw=b"x" * (64 * 1024 + 1),
        content_type="application/json",
    )
    call(base, f"/proofs/{alert}/verify", 415, raw=original, content_type="text/plain")
    call(base, f"/proofs/{alert}/verify", 422, raw=b"", content_type="application/json")
    print(
        json.dumps(
            {
                "transactions": metrics["transactions"],
                "predictions": metrics["predictions"],
                "confirmed_proofs": metrics["confirmed_proofs"],
                "severity_counts": metrics["severities"],
                "verified_alert": alert,
                "kafka_lag": health["kafka_lag"],
            }
        )
    )


def check_run(base, run_id):
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        run = call(base, f"/simulations/{run_id}")
        assert run["status"] != "FAILED", run
        if run["status"] == "SUCCEEDED" and all(
            row["severity"] for row in run["results"]
        ):
            assert run["completed_transactions"] == run["planned_transactions"]
            for row in run["results"]:
                detail = call(base, f"/transactions/{row['event_id']}")
                assert detail["transaction"]["tx_hash"] == row["tx_hash"]
                assert detail["predictions"][0]["severity"] == row["severity"]
                if row["alert_id"]:
                    alert = call(base, f"/alerts/{row['alert_id']}")
                    assert alert["alert"]["event_id"] == row["event_id"]
            print(json.dumps(run))
            return
        time.sleep(1)
    raise AssertionError(f"Run {run_id} did not reach scoring within 90 seconds")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--evidence", type=Path, default=Path("data/evidence"))
    parser.add_argument("--expect-predictions", type=int)
    parser.add_argument("--expect-proofs", type=int)
    simulation = parser.add_mutually_exclusive_group()
    simulation.add_argument("--launch", choices=tuple(f"S{i}" for i in range(1, 7)))
    simulation.add_argument("--run")
    args = parser.parse_args()
    check_api(args.url, args.evidence, args.expect_predictions, args.expect_proofs)
    run_id = args.run
    if args.launch:
        queued = call(args.url, "/simulations", 202, payload={"scenario": args.launch})
        assert queued["status"] in {"QUEUED", "RUNNING", "SUCCEEDED"}
        run_id = queued["run_id"]
    if run_id:
        check_run(args.url, run_id)


if __name__ == "__main__":
    main()
