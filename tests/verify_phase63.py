"""Reconcile every network edge with its receipt, token transfer and database rows.

Read-only. Run it with tests/verify_live.sh api verify_phase63. The expected values come from chain logs and
single-table reads, not from the endpoint's own query.
"""

import json
import time
from collections import Counter
from urllib.request import urlopen

from web3.logs import DISCARD

from backend.lab_chain import lab_chain
from tests.database_access import read_only_database

EVENTS = {
    "Payment": "PAYMENT",
    "LoanIssued": "LOAN_ISSUED",
    "LoanRepaid": "LOAN_REPAID",
}


def fetch(query=""):
    with urlopen(f"http://127.0.0.1:8000/network?{query}", timeout=10) as response:
        return json.load(response)


def groups(rows):
    counts, totals = Counter(), Counter()
    for source, target, operation, amount in rows:
        counts[source, target, operation] += 1
        totals[source, target, operation] += int(amount)
    return counts, totals


def main():
    started = time.perf_counter()
    graph = fetch("limit=1000")
    elapsed = round((time.perf_counter() - started) * 1000)
    edges = {event["event_id"]: event for event in graph["events"]}
    assert len(edges) == len(graph["events"]), "duplicate edge"
    assert not graph["truncated"], "This check needs the complete history"

    web3, _, contracts = lab_chain()
    platform, token = contracts["DeFiPlatform"], contracts["DemoToken"]
    expected = {}
    for name, operation in EVENTS.items():
        for log in getattr(platform.events, name)().get_logs(from_block=0):
            tx_hash = "0x" + bytes(log["transactionHash"]).hex()
            receipt = web3.eth.get_transaction_receipt(tx_hash)
            transfers = token.events.Transfer().process_receipt(receipt, errors=DISCARD)
            assert receipt["status"] == 1 and len(transfers) == 1, tx_hash
            moved = list(transfers[0]["args"].values())
            expected[f"{web3.eth.chain_id}:{tx_hash}:{log['logIndex']}"] = (
                moved[0].lower(),
                moved[1].lower(),
                operation,
                str(moved[2]),
                log["blockNumber"],
            )
            assert log["args"]["amount"] == moved[2], tx_hash
    assert edges.keys() == expected.keys(), edges.keys() ^ expected.keys()
    for event_id, value in expected.items():
        edge = edges[event_id]
        actual = tuple(
            edge[key]
            for key in ("source", "target", "operation", "amount_raw", "block_number")
        )
        assert actual == value, (event_id, actual, value)

    with read_only_database() as db:
        predictions = {
            row["event_id"]: row
            for row in db.execute(
                "SELECT * FROM predictions WHERE retracted_at IS NULL"
            ).fetchall()
        }
        alerts = {
            row["event_id"]: row["alert_id"]
            for row in db.execute(
                "SELECT * FROM alerts WHERE retracted_at IS NULL"
            ).fetchall()
        }
        proofs = {
            row["alert_id"]: row
            for row in db.execute("SELECT * FROM audit_proofs").fetchall()
        }
        orphaned = db.execute("SELECT count(*) AS n FROM orphaned_transactions")
        orphaned = orphaned.fetchone()["n"]
    for event_id, edge in edges.items():
        prediction = predictions.get(event_id)
        assert (edge["prediction_status"] == "PENDING") == (prediction is None)
        for key in ("severity", "risk_score", "model_version", "revision"):
            if prediction:
                assert edge[key] == prediction[key], (event_id, key)
        assert edge["alert_id"] == alerts.get(event_id), event_id
        proof = proofs.get(edge["alert_id"], {})
        assert edge["proof_status"] == proof.get("status"), event_id
        assert edge["anchor_tx_hash"] == proof.get("anchor_tx_hash"), event_id

    counts, totals = groups(value[:4] for value in expected.values())
    actual = groups(
        (e["source"], e["target"], e["operation"], e["amount_raw"])
        for e in graph["events"]
    )
    assert (counts, totals) == actual
    for entity in graph["entities"]:
        life, address = entity["lifetime"], entity["address"]
        incoming = sum(v for (_, to, _), v in totals.items() if to == address)
        outgoing = sum(v for (source, _, _), v in totals.items() if source == address)
        if life is None:
            assert incoming == outgoing == 0
        else:
            assert (life["incoming_raw"], life["outgoing_raw"]) == (
                str(incoming),
                str(outgoing),
            ), address

    # Every server filter must return exactly the events a plain scan selects.
    rows = graph["events"]
    actor = next(e["address"] for e in graph["entities"] if e["label"] == "actor-01")
    run = graph["runs"][0]["run_id"] if graph["runs"] else None
    checks = {
        "operation=PAYMENT": lambda e: e["operation"] == "PAYMENT",
        "severity=CRITICAL": lambda e: e["severity"] == "CRITICAL",
        "severity=PENDING": lambda e: e["severity"] is None,
        "wallet=actor-01": lambda e: actor in (e["source"], e["target"]),
        "min_amount=50&max_amount=100.5": lambda e: (
            50 * 10**18 <= int(e["amount_raw"]) <= 1005 * 10**17
        ),
        f"tx_hash={rows[0]['tx_hash']}": lambda e: e["tx_hash"] == rows[0]["tx_hash"],
        "operation=LOAN_ISSUED&severity=CRITICAL&wallet=actor-01": lambda e: (
            e["operation"] == "LOAN_ISSUED"
            and e["severity"] == "CRITICAL"
            and actor in (e["source"], e["target"])
        ),
    }
    if run:
        checks[f"run_id={run}"] = lambda e: e["run_id"] == run
    for query, wanted in checks.items():
        found = {e["event_id"] for e in fetch("limit=1000&" + query)["events"]}
        assert found == {e["event_id"] for e in rows if wanted(e)}, query

    report = {
        "status": "ok",
        "edges": len(edges),
        "chain_events": len(expected),
        "operations": Counter(e["operation"] for e in rows),
        "severities": Counter(e["severity"] or "PENDING" for e in rows),
        "alerts": sum(e["alert_id"] is not None for e in rows),
        "confirmed_proofs": sum(e["proof_status"] == "CONFIRMED" for e in rows),
        "total_raw": str(sum(int(e["amount_raw"]) for e in rows)),
        "orphaned_events": orphaned,
        "directed_relationships": len(counts),
        "repeated_relationships": sum(count > 1 for count in counts.values()),
        "bidirectional_pairs": len(
            {
                frozenset((a, b))
                for a, b, _ in counts
                if any((x, y) == (b, a) for x, y, _ in counts)
            }
        ),
        "filters_checked": len(checks),
        "endpoint_ms": elapsed,
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
