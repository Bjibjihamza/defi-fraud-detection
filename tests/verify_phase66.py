"""Reconcile the ML and data quality API with plain queries and files. Read-only.

Run with tests/verify_live.sh api verify_phase66. It fails if a stored record changes.
"""

import hashlib
import json
import time
from collections import Counter

from tests.database_access import read_only_database
from tests.verify_phase65 import API, PROXY, call, fetch, tables

MODEL = "random_forest-v2-2d1e66f40d4c"
PATHS = ("model", "evaluation", "datasets", "features?name=amount", "explainability", "coverage", "shift", "quality")
EXPECTED = {
    "elevated": ([[4235, 205], [1059, 501]], 0.7096, 0.3212, 0.442, 0.0462),
    "critical": ([[4393, 47], [1277, 283]], 0.8576, 0.1814, 0.299, 0.0106),
}
SAMPLES = """
    SELECT t.operation, e.features->>%s AS value FROM transactions t
    JOIN enriched_transactions e USING (event_id)
"""


def close(first, second, tolerance=1e-9):
    return abs(first - second) <= tolerance * max(1, abs(second))


def static(db):
    model = fetch("/ml/model")["model"]
    metadata = open("/workspace/model/metadata.json", "rb").read()
    assert model["version"] == MODEL and model["thresholds"] == {"elevated": 95, "critical": 99}
    assert model["metadata_sha256"] == hashlib.sha256(metadata).hexdigest()
    frozen = json.loads(metadata)
    assert model["features"] == frozen["feature_order"] and len(model["features"]) == 11
    assert model["parameters"] == frozen["parameters"]["random_forest"]
    assert model["training_provenance"] == frozen["training_provenance"]

    data = fetch("/ml/evaluation")
    forest = data["models"]["random_forest"]
    for level, (matrix, precision, recall, f1, fpr) in EXPECTED.items():
        found = forest["result"][level]
        assert found["confusion_matrix"] == matrix, found
        assert round(found["precision"], 4) == precision and round(found["recall"], 4) == recall
        assert round(found["f1"], 3) == f1 and round(found["false_positive_rate"], 4) == fpr
    assert round(forest["result"]["elevated"]["pr_auc_average_precision"], 3) == 0.588
    original = data["original"]["models"]["isolation_forest"]["elevated"]
    assert round(original["false_positive_rate"], 4) == 0.7488 and data["original"]["events"] == 3000
    assert set(data["models"]) == {"global_iforest", "per_operation_iforest", "random_forest", "statistical_rule"}
    repayments = fetch("/ml/evaluation?scope=LOAN_REPAID")["models"]["random_forest"]["result"]
    assert repayments["curve"] is None and repayments["elevated"]["anomalous"] == 0

    found = fetch("/ml/datasets")
    sizes = {item["key"]: (item["events"], item["normal"], item["anomalous"], item["seed"]) for item in found["datasets"]}
    assert sizes["supervised"] == (12000, 8685, 3315, 31047)
    assert sizes["validation"] == (4000, 2878, 1122, 81037) and sizes["test"] == (6000, 4440, 1560, 95063)
    assert sum(size[0] for size in sizes.values()) == 37000
    assert all(check["passed"] == check["total"] > 0 for check in found["checks"])
    recorded = [check["id"] for check in found["checks"] if check["evidence"] == "RECORDED"]
    assert recorded == ["point_in_time"], recorded
    print(f"static: model, metrics, {len(sizes)} splits and {len(found['checks'])} checks agree")


def live(db):
    shift, quality = fetch("/ml/shift"), fetch("/ml/quality")
    rows = db.execute(
        "SELECT t.operation, p.severity, count(*) AS n FROM transactions t JOIN predictions p USING (event_id, revision) "
        "WHERE p.retracted_at IS NULL GROUP BY 1, 2"
    ).fetchall()
    for operation, item in shift["operations"].items():
        expected = {row["severity"]: row["n"] for row in rows if row["operation"] == operation}
        assert item["severities"] == expected and item["events"] == sum(expected.values()) == sum(item["scores"])
    total = db.execute("SELECT count(*) AS n FROM transactions").fetchone()["n"]
    assert shift["events"] == quality["events"] == total

    compared = 0
    for item in shift["comparisons"]:
        stored = db.execute(f"SELECT value FROM ({SAMPLES}) x WHERE operation=%s", (item["feature"], item["operation"])).fetchall()
        values = [row["value"] for row in stored]
        found = item["live"]
        assert (found["count"], found["missing"]) == (len(values), values.count(None))
        if shift["edges"][item["feature"]] is None:
            assert found["true"] == values.count("true")
        else:
            row = db.execute(
                "SELECT percentile_cont(ARRAY[0.05,0.25,0.5,0.75,0.95]) WITHIN GROUP (ORDER BY value::float8) AS q "
                f"FROM ({SAMPLES}) x WHERE operation=%s", (item["feature"], item["operation"]),
            ).fetchone()
            assert all(map(close, found["quantiles"], row["q"])), item
            assert sum(found["histogram"]) == len(values) - values.count(None)
        if item["distance"] is not None and found["histogram"]:
            gaps, first, second = [], 0, 0
            for a, b in zip(found["histogram"], item["reference"]["histogram"]):
                first, second = first + a, second + b
                gaps.append(abs(first / sum(found["histogram"]) - second / sum(item["reference"]["histogram"])))
            assert close(item["distance"], max(gaps)), item
        compared += 1
    missing = db.execute("SELECT count(*) AS n FROM enriched_transactions WHERE context_missing").fetchone()["n"]
    assert quality["context_missing"] == missing
    late = db.execute(
        "SELECT count(*) AS n FROM transactions t JOIN sessions s USING (chain_id, tx_hash) WHERE s.received_at > t.context_deadline"
    ).fetchone()["n"]
    assert quality["late_sessions"] == late
    timing = db.execute(
        "SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM enriched_at-received_at)*1000) AS median "
        "FROM transactions JOIN enriched_transactions USING (event_id)"
    ).fetchone()["median"]
    assert close(next(t for t in quality["timings"] if t["id"] == "enrich")["p50_ms"], float(timing), 1e-6)
    for check in quality["checks"]:
        assert check["id"] == "context" or check["passed"] == check["total"], check
    text = json.dumps([shift, quality]).lower()
    assert not any(word in text for word in ('"precision"', '"recall"', '"accuracy"', '"f1"', '"label"'))
    print(f"live: {total} events, {compared} distributions, {len(quality['checks'])} checks; severities {[dict(i['severities']) for i in shift['operations'].values()]}")


def explanations(db):
    states, worst = Counter(), 0
    for row in db.execute("SELECT event_id, risk_score, features FROM predictions WHERE retracted_at IS NULL").fetchall():
        found = fetch(f"/ml/explanations/{row['event_id']}")
        states[found["state"]] += 1
        if found["state"] != "AVAILABLE":
            assert found["contributions"] is None and found["raw_output"] is None
            continue
        assert {c["feature"]: c["value"] for c in found["contributions"]} == row["features"]
        total = found["background"]["mean_output"] + sum(c["contribution"] for c in found["contributions"])
        worst = max(worst, abs(total - found["raw_output"]))
        cutoffs = found["raw_cutoffs"]
        assert (found["raw_output"] > cutoffs["critical"]) == (row["risk_score"] >= 99)
        assert (found["raw_output"] > cutoffs["elevated"]) == (row["risk_score"] >= 95)
    assert worst < 1e-9
    covered = fetch("/ml/coverage")
    assert covered["predictions"] == sum(states.values()) and covered["explained"] == states["AVAILABLE"]
    assert covered["not_explained"] == states["NOT_COMPUTED"]
    print(f"explanations: {dict(states)}, largest additivity error {worst:.1e}, thresholds consistent")


def access():
    for path in PATHS:
        assert fetch(f"/ml/{path}", PROXY)["schema_version"] == 1
        assert call(PROXY, f"/ml/{path}")[2]["Cache-Control"] == "no-store"
        for method in ("POST", "PUT", "DELETE"):
            assert call(PROXY, f"/ml/{path}", method)[0] in (403, 405), (path, method)
            assert call(API, f"/ml/{path}", method)[0] == 405
    page = call(PROXY.removesuffix("/api"), "/")[1]
    for path in ("report.json", "explanations.json", "..%2f..%2fmodel%2fmetadata.json", "../metrics/../../data/ml", "datasets/test", "train"):
        status, body, _ = call(PROXY, f"/ml/{path}")
        assert status in (400, 403, 404) or body == page, (path, status)
        assert call(API, f"/ml/{path}")[0] == 404, path
    for name in ("..%2f..%2freport", "label", "operation_type", "__class__"):
        assert call(API, f"/ml/features?name={name}")[0] == 422
    assert call(API, "/ml/evaluation?scope=x")[0] == 422
    for event, expected in (("31337:0x" + "0" * 64 + ":0", 404), ("..%2freport", 422)):
        assert call(API, f"/ml/explanations/{event}")[0] in (expected, 404)
    print("access: GET only, allowlisted paths only, no dataset or file path accepted")


def speed():
    result = {}
    for path in PATHS:
        times = []
        for _ in range(12):
            start = time.perf_counter()
            size = len(call(PROXY, f"/ml/{path}")[1])
            times.append((time.perf_counter() - start) * 1000)
        times.sort()
        result[path.split("?")[0]] = f"{times[6]:.0f}/{times[-1]:.0f} ms, {size / 1024:.0f} KiB"
    print("proxy median/maximum of 12:", result)


def main():
    with read_only_database() as db:
        before = tables(db)
        static(db)
        live(db)
        explanations(db)
        access()
        speed()
        assert tables(db) == before
    print({name: row["n"] for name, row in before.items()}, "unchanged")


if __name__ == "__main__":
    main()
