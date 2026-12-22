"""Reconcile the Investigation Center with single-table reads and chain receipts.

Read-only. Run it with tests/verify_live.sh api verify_phase64. Expected values are computed
here in Python from plain rows, not with the endpoint's own query.
"""

import json
import math
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from statistics import median
from urllib.error import HTTPError
from urllib.request import urlopen

from backend.lab_chain import lab_chain
from tests.database_access import read_only_database

BASE = "http://127.0.0.1:8000/investigation/events"
UNIT = 10**18


def fetch(path=""):
    started = time.perf_counter()
    with urlopen(BASE + path, timeout=15) as response:
        value = json.load(response)
    return value, (time.perf_counter() - started) * 1000


def everything(query="", size=100):
    items, offset = [], 0
    while True:
        page = fetch(f"?limit={size}&offset={offset}&{query}")[0]
        items += page["items"]
        offset += size
        if offset >= page["total"]:
            assert len(items) == page["total"], query
            return items


def when(text):
    return text and datetime.fromisoformat(text)


def position(row):
    return row["block_number"], row["tx_index"], row["log_index"]


def direction(row):
    contract, actor = row["contract_address"], row["actor"]
    return {
        "PAYMENT": (actor, row["recipient"]),
        "LOAN_ISSUED": (contract, actor),
        "LOAN_REPAID": (actor, contract),
    }[row["operation"]]


def check_history(row, rows, detail):
    """The history shown must equal the strict prefix and agree with the stored inputs."""
    actor, features, history = row["actor"], detail["features"], detail["history"]
    prefix = [r for r in rows if position(r) < position(row)]
    related = [r for r in prefix if actor in (r["actor"], r["recipient"])]
    own = [r for r in prefix if r["actor"] == actor]
    same = [r for r in own if r["operation"] == row["operation"]]
    assert history["total"] == len(related)
    assert len(history["recent"]) == min(25, len(related))
    for side, index in (("outgoing", 0), ("incoming", 1)):
        flow = [r["amount_raw"] for r in related if direction(r)[index] == actor]
        assert history[side] == {"count": len(flow), "total_raw": str(int(sum(flow)))}
    counts = Counter(r["operation"] for r in own)
    assert {o["operation"]: o["count"] for o in history["operations"]} == counts
    debts = {}
    for item in own:
        if item["operation"] == "LOAN_ISSUED":
            debts[item["loan_id"]] = item["amount_raw"]
        elif item["operation"] == "LOAN_REPAID":
            debts[item["loan_id"]] = item["remaining_debt_raw"]
    active = sum(debt > 0 for debt in debts.values())
    assert history["active_loans"] == active == features["active_loans"]
    assert history["loans_issued"] == len(debts)
    # These model inputs can be recomputed from the same prefix.
    assert math.isclose(features["amount"], row["amount_raw"] / UNIT)
    assert features["history_missing"] == (not same)
    if same:
        mean = sum(r["amount_raw"] for r in same) / len(same) / UNIT
        assert math.isclose(features["avg_amount"], mean, rel_tol=1e-9)
    else:
        assert features["avg_amount"] is features["amount_ratio"] is None
    if row["operation"] == "PAYMENT":
        paid = sum(r["recipient"] == row["recipient"] for r in own)
        assert history["prior_payments_to_recipient"] == paid
        assert features["new_recipient"] == (paid == 0)
    return len(related)


def main():
    with read_only_database() as db:

        def table(query):
            return db.execute(query).fetchall()

        rows = table("SELECT * FROM transactions")
        predictions = {
            r["event_id"]: r
            for r in table("SELECT * FROM predictions WHERE retracted_at IS NULL")
        }
        alerts = {
            r["event_id"]: r
            for r in table("SELECT * FROM alerts WHERE retracted_at IS NULL")
        }
        proofs = {r["alert_id"]: r for r in table("SELECT * FROM audit_proofs")}
        enriched = {
            r["event_id"]: r for r in table("SELECT * FROM enriched_transactions")
        }
        steps = {
            r["tx_hash"]: r
            for r in table("SELECT * FROM lab_steps WHERE tx_hash IS NOT NULL")
        }
        collected = {
            (r["tx"], int(r["log"])): r["created_at"]
            for r in table(
                "SELECT payload->>'tx_hash' AS tx,payload->>'log_index' AS log,created_at"
                " FROM outbox WHERE payload->>'kind'='event' ORDER BY seq DESC"
            )
        }
    by_id = {row["event_id"]: row for row in rows}
    listed = everything()
    assert [r["event_id"] for r in listed] == [
        r["event_id"] for r in sorted(rows, key=position, reverse=True)
    ]
    assert everything(size=7) == listed, "pages of 7 differ from pages of 100"
    for item in listed:
        row = by_id[item["event_id"]]
        prediction, alert = predictions[row["event_id"]], alerts.get(row["event_id"])
        proof = proofs.get(alert["alert_id"]) if alert else None
        assert (item["source"], item["target"]) == direction(row)
        assert item["amount_raw"] == str(int(row["amount_raw"]))
        for key in ("risk_score", "severity", "model_version"):
            assert item[key] == prediction[key], key
        assert item["alert_id"] == (alert and alert["alert_id"])
        assert item["audit_status"] == (proof["status"] if proof else "NONE")
    alert_rows = everything("alerts_only=true&sort=detected")
    assert {r["alert_id"] for r in alert_rows} == {
        a["alert_id"] for a in alerts.values()
    }

    order = {
        "time": position,
        "amount": lambda r: r["amount_raw"],
        "score": lambda r: predictions[r["event_id"]]["risk_score"],
        "operation": lambda r: r["operation"],
        "detected": lambda r: alerts[r["event_id"]]["raised_at"],
    }
    for sort, key in order.items():
        for way in ("asc", "desc"):
            scope = "&alerts_only=true" if sort == "detected" else ""
            values = [
                key(by_id[r["event_id"]])
                for r in everything(f"sort={sort}&direction={way}{scope}")
            ]
            assert values == sorted(values, reverse=way == "desc"), (sort, way)

    actor = next(
        a for a, label in fetch("?limit=1")[0]["labels"].items() if label == "actor-01"
    )
    middle = sorted(rows, key=position)[len(rows) // 2]["block_timestamp"]
    text = middle.isoformat().replace("+00:00", "Z")
    run = next(r["run_id"] for r in listed if r["run_id"])
    checks = {
        "operation=PAYMENT&operation=LOAN_ISSUED": lambda e: (
            e["operation"] != "LOAN_REPAID"
        ),
        "wallet=actor-01": lambda e: actor in (e["source"], e["target"]),
        f"wallet={actor[:12]}": lambda e: actor in (e["source"], e["target"]),
        f"tx_hash={listed[3]['tx_hash'][:20]}": lambda e: (
            e["tx_hash"] == listed[3]["tx_hash"]
        ),
        f"start={text}": lambda e: when(e["block_timestamp"]) >= middle,
        f"end={text}": lambda e: when(e["block_timestamp"]) < middle,
        "min_amount=50&max_amount=100.5": lambda e: (
            50 * UNIT <= int(e["amount_raw"]) <= 1005 * UNIT // 10
        ),
        "min_score=95&max_score=98.99": lambda e: 95 <= e["risk_score"] <= 98.99,
        "severity=CRITICAL&severity=ELEVATED": lambda e: e["severity"] != "NORMAL",
        "severity=PENDING": lambda e: e["severity"] is None,
        "audit_status=CONFIRMED": lambda e: e["audit_status"] == "CONFIRMED",
        "audit_status=NONE&severity=ELEVATED": lambda e: e["severity"] == "ELEVATED",
        f"run_id={run}": lambda e: e["run_id"] == run,
        "scope=historical": lambda e: not e["canonical"],
        "operation=LOAN_REPAID&severity=CRITICAL&wallet=actor-01&min_amount=20": lambda e: (
            e["operation"] == "LOAN_REPAID"
            and e["severity"] == "CRITICAL"
            and actor in (e["source"], e["target"])
            and int(e["amount_raw"]) >= 20 * UNIT
        ),
    }
    matched = {}
    for query, wanted in checks.items():
        found = [e["event_id"] for e in everything(query)]
        assert found == [e["event_id"] for e in listed if wanted(e)], query
        matched[query.replace(actor[:12], "<address prefix>")] = len(found)
    for query in ("limit=101", "sort=x", "min_score=9&max_score=1", "wallet=%27--"):
        try:
            fetch("?" + query)
        except HTTPError as error:
            assert error.code == 422, query
            assert "detail" in json.load(error)
        else:
            raise AssertionError(f"accepted {query}")

    web3, _, _ = lab_chain()
    states, missing_context = {}, 0

    def inspect(row):
        event_id = row["event_id"]
        detail, elapsed = fetch(f"/{event_id}")
        prediction, alert = predictions[event_id], alerts.get(event_id)
        assert detail["features"] == prediction["features"] == enriched[event_id]["features"]
        assert len(detail["features"]) == 11
        shown = detail["prediction"]
        for key in ("risk_score", "severity", "scoring_ms", "model_version"):
            assert shown[key] == prediction[key], key
        assert (shown["elevated_threshold"], shown["critical_threshold"]) == (95, 99)
        rank = detail["calibration"]
        assert rank["lower_scoring_events"] is not None
        assert math.isclose(
            100 * rank["lower_scoring_events"] / rank["validation_events"],
            shown["risk_score"],
        )
        stages, step = detail["stages"], steps.get(row["tx_hash"], {})
        proof = proofs.get(alert["alert_id"]) if alert else None
        recorded = {
            "submitted": step.get("submitted_at"),
            "mined": step.get("receipt_at"),
            "collected": collected[row["tx_hash"], row["log_index"]],
            "features": enriched[event_id]["enriched_at"],
            "prediction": prediction["scored_at"],
            "alert": alert and alert["raised_at"],
            "proof": proof and proof["confirmed_at"],
        }
        for stage, at in recorded.items():
            assert when(stages[stage]["at"]) == at, (event_id, stage)
        assert (stages["correlated"]["state"] == "INCOMPLETE") == (
            enriched[event_id]["context_missing"]
        )
        prior = check_history(row, rows, detail)
        chain, chain_ms = fetch(f"/{event_id}/execution")
        receipt = chain["receipt"]
        actual = web3.eth.get_transaction_receipt(row["tx_hash"])
        assert receipt["status"] == "SUCCESS" and actual.status == 1
        assert receipt["matches_record"] and receipt["gas_used"] == actual.gasUsed
        assert receipt["effective_gas_price"] == str(actual.effectiveGasPrice)
        selected = [e for e in receipt["events"] if e["selected"]]
        assert len(selected) == 1
        values = {a["name"]: a["value"] for a in selected[0]["arguments"]}
        assert values["amount"] == str(int(row["amount_raw"]))
        assert values["actor"].lower() == row["actor"]
        if proof:
            assert chain["registry"]["matches_record"]
        return stages, enriched[event_id]["context_missing"], prior, elapsed, chain_ms

    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(inspect, rows))
    for stages, missing, *_ in results:
        missing_context += missing
        for stage, value in stages.items():
            states.setdefault(stage, Counter())[value["state"]] += 1

    def timing(path):
        values = sorted(fetch(path)[1] for _ in range(15))
        return {"median_ms": round(median(values)), "max_ms": round(values[-1])}

    sample = f"/{listed[0]['event_id']}"
    report = {
        "status": "ok",
        "events": len(listed),
        "severities": Counter(r["severity"] for r in listed),
        "alerts": len(alert_rows),
        "confirmed_proofs": sum(r["audit_status"] == "CONFIRMED" for r in listed),
        "details_checked": len(results),
        "feature_values_checked": 11 * len(results),
        "receipts_checked": len(results),
        "missing_context": missing_context,
        "largest_history": max(result[2] for result in results),
        "stages": states,
        "sorts_checked": 2 * len(order),
        "filters": matched,
        "sequential_latency": {
            "list_25": timing("?limit=25"),
            "alerts_by_score": timing("?limit=25&alerts_only=true&sort=score"),
            "detail": timing(sample),
            "execution": timing(sample + "/execution"),
        },
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
