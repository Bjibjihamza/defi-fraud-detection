"""Reconcile every audit proof and exercise tampering and access limits. Read-only.

Run with tests/verify_live.sh api verify_phase65. Expected values are computed here from the
files, plain table rows and direct chain reads, not with the endpoints' own query. Candidates
exist only in memory. The script fails if a block, a record or an evidence file changes.
"""

import hashlib
import http.client
import json
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

from web3 import Web3

from backend.lab_chain import lab_chain
from tests.database_access import read_only_database

API, PROXY = "http://127.0.0.1:8000", "http://sentinel:8080/api"
ROOT = Path("/workspace/data/evidence")
LIMIT = 64 * 1024
BINARY = {"Content-Type": "application/octet-stream"}
WATCHED = "transactions predictions alerts audit_proofs audit_attempts outbox jobs".split()


def call(base, path, method="GET", body=None, headers=None):
    """Raw HTTP, so that a client library cannot normalize a hostile path."""
    target = urlsplit(base)
    connection = http.client.HTTPConnection(target.hostname, target.port, timeout=15)
    try:
        connection.request(method, target.path + path, body, headers or {})
        reply = connection.getresponse()
        return reply.status, reply.read(), reply.headers
    finally:
        connection.close()


def fetch(path, base=API):
    status, body, _ = call(base, path)
    assert status == 200, (path, status, body[:200])
    return json.loads(body)


def sha(content):
    return "0x" + hashlib.sha256(content).hexdigest()


def verify(alert_id, content, base=API):
    status, body, _ = call(base, f"/proofs/{alert_id}/verify", "POST", content, BINARY)
    result = json.loads(body)
    assert status == 200 and result["file_digest"] == sha(content), (status, result)
    return result


def tables(db):
    names = [
        name
        for name in WATCHED
        if db.execute("SELECT to_regclass(%s) AS name", (name,)).fetchone()["name"]
    ]
    return {
        name: db.execute(
            f"SELECT count(*) AS n, md5(string_agg(t::text, '' ORDER BY t::text)) AS hash FROM {name} t"
        ).fetchone()
        for name in names
    }


def files():
    return {
        str(path.relative_to(ROOT)): (path.stat().st_mtime_ns, sha(path.read_bytes()))
        for path in ROOT.rglob("*")
        if path.is_file()
    }


def reconcile(row, alert, event, web3, registry, first_block):
    alert_id = row["alert_id"]
    raw = (ROOT / f"{alert_id[2:]}.json").read_bytes()
    status, served, headers = call(API, f"/audit/proofs/{alert_id}/evidence")
    assert status == 200 and served == raw, alert_id
    assert headers["Content-Disposition"].startswith("attachment;")
    document = json.loads(raw)
    digest = sha(raw)
    # Registry storage, read directly.
    event_digest, anchored, issuer = registry.functions.getProof(alert_id).call()
    assert Web3.to_hex(anchored) == digest == row["digest"], alert_id
    assert Web3.to_hex(event_digest) == sha(row["event_id"].encode()), alert_id
    # Anchor receipt with its single registry log.
    receipt = web3.eth.get_transaction_receipt(row["anchor_tx_hash"])
    assert receipt.status == 1 and receipt.to == registry.address, alert_id
    logs = registry.events.ProofAnchored().process_receipt(receipt)
    assert len(logs) == 1 and Web3.to_hex(logs[0]["args"]["alertId"]) == alert_id
    assert receipt["from"] == issuer and receipt.blockNumber >= first_block
    assert (receipt.blockNumber, Web3.to_hex(receipt.blockHash), receipt.gasUsed) == (
        row["anchor_block"], row["anchor_block_hash"], row["gas_used"],
    ), alert_id
    # Evidence, alert and event revision describe the same record.
    assert document["alert_id"] == alert_id == alert["alert_id"]
    assert document["event_id"] == row["event_id"] == event["event_id"]
    assert document["event_revision"] == alert["revision"] == event["revision"]
    assert document["block_hash"] == event["block_hash"]
    assert document["amount_raw"] == str(event["amount_raw"])
    assert document["model_version"] == alert["model_version"]

    detail, live = fetch(f"/audit/proofs/{alert_id}"), fetch(f"/audit/proofs/{alert_id}/chain")
    assert detail["proof"]["digest"] == digest and detail["evidence"]["size"] == len(raw)
    assert detail["registry_address"] == registry.address.lower() == live["registry_address"]
    assert detail["gas_cost_wei"] == str(receipt.gasUsed * receipt.effectiveGasPrice)
    assert detail["proof"]["risk_score"] == document["risk_score"]
    assert live["registry"]["digest"] == digest
    assert live["registry"]["digest_matches_record"] and live["registry"]["event_matches_record"]
    assert live["receipt"]["matches_record"] and live["receipt"]["status"] == "SUCCESS"
    result = verify(alert_id, raw)
    assert result["status"] == "VERIFIED" and result["registry_digest"] == digest, result
    assert result["anchor_tx_hash"] == row["anchor_tx_hash"], alert_id
    return raw


def experiments(alert_id, raw):
    amount = json.loads(raw)["amount_raw"].encode()
    digit = b"1" if amount[:1] != b"1" else b"2"
    edits = {
        "original": (raw, "VERIFIED"),
        "one digit": (raw.replace(b'"' + amount, b'"' + digit + amount[1:], 1), "MISMATCH"),
        "text field": (raw.replace(b"CRITICAL", b"ELEVATED", 1), "MISMATCH"),
        "added space": (raw + b" ", "MISMATCH"),
        "removed line break": (raw.rstrip(b"\n"), "MISMATCH"),
        "reserialized": (json.dumps(json.loads(raw), indent=2).encode(), "MISMATCH"),
        "malformed JSON": (b"{" + raw, "MISMATCH"),
        "binary": (bytes(range(256)), "MISMATCH"),
        "deep nesting": (b"[" * 60_000, "MISMATCH"),
        "largest upload": (b"x" * LIMIT, "MISMATCH"),
        "restored": (bytes(raw), "VERIFIED"),
    }
    report = {}
    for name, (candidate, expected) in edits.items():
        assert (candidate == raw) == (expected == "VERIFIED"), name
        for base in (API, PROXY):
            result = verify(alert_id, candidate, base)
            assert result["status"] == expected, (name, result)
            assert result["registry_digest"] == sha(raw)
        bits = (int(sha(raw), 16) ^ int(result["file_digest"], 16)).bit_count()
        report[name] = f"{result['status']}, {bits} of 256 bits differ"
    return report


def security(alert_id, other, raw):
    known = f"/audit/proofs/{alert_id}/evidence"
    # Evidence of one alert must not verify for another one.
    assert verify(other, raw)["status"] == "MISMATCH"
    missing = "0x" + "0" * 64
    assert verify(missing, raw)["status"] == "MISSING"
    refused = [
        f"/audit/proofs/{missing}/evidence",
        "/audit/proofs/verification-report/evidence",
        "/audit/proofs/verification%2flive-report/evidence",
        "/audit/proofs/../../../etc/passwd/evidence",
        "/audit/proofs/..%2f..%2fdeployments%2fphase2-reference.json/evidence",
        "/audit/proofs/%2e%2e/%2e%2e/.env",
        f"/audit/proofs/{alert_id}%2f..%2fverification%2flive-report.json/evidence",
        f"/audit/proofs/{alert_id}%00/evidence",
        f"/audit/proofs/{alert_id.upper()}/evidence",
        f"/audit/proofs/{alert_id}/evidence/../../../../.env",
    ]
    page = call(PROXY.removesuffix("/api"), "/")[1]
    assert b'<div id="root">' in page
    for base in (API, PROXY):
        for path in refused:
            status, body, _ = call(base, path)
            # Nginx resolves ".." first. A path that leaves /api/ gets the public app page.
            if not (base == PROXY and status == 200 and body == page):
                assert status in {400, 403, 404, 422}, (base, path, status)
        status, _, _ = call(base, f"/proofs/{alert_id}/verify", "POST", b"x" * (LIMIT + 1), BINARY)
        assert status == 413, (base, status)
        for body, headers, expected in (
            (b"", BINARY, 422),
            (raw, {"Content-Type": "text/html"}, 415),
            (raw, {"Content-Type": "multipart/form-data"}, 415),
        ):
            status, _, _ = call(base, f"/proofs/{alert_id}/verify", "POST", body, headers)
            assert status == expected, (base, headers, status)
        for method in ("POST", "PUT", "DELETE", "PATCH"):
            assert call(base, known, method, b"{}", BINARY)[0] in {403, 405}, (base, method)
    # A large body is refused by the proxy before it reaches the API.
    status, _, _ = call(PROXY, f"/proofs/{alert_id}/verify", "POST", b"x" * 80_000, BINARY)
    assert status == 413
    # A client path or query cannot choose a file.
    for query in ("?path=/etc/passwd", "?file=../deployments/phase2-reference.json"):
        assert call(PROXY, known + query)[1] == raw
    return len(refused)


def check_list(rows):
    ids = {row["alert_id"] for row in rows}
    pages, offset = [], 0
    while offset < len(rows):
        pages += fetch(f"/audit/proofs?limit=10&offset={offset}")["items"]
        offset += 10
    assert len(pages) == len(ids) and {p["alert_id"] for p in pages} == ids
    for key, column in (
        ("alert_id", "alert_id"), ("digest", "digest"),
        ("anchor_tx_hash", "anchor_tx_hash"),
    ):
        for row in rows[:5]:
            found = fetch(f"/audit/proofs?{key}={row[column][:20]}")
            assert [p["alert_id"] for p in found["items"]] == [row["alert_id"]], key
    for sort, field in (("gas", "gas_used"), ("score", "risk_score"), ("block", "anchor_block")):
        for way in ("asc", "desc"):
            values = [p[field] for p in fetch(f"/audit/proofs?limit=100&sort={sort}&direction={way}")["items"]]
            assert values == sorted(values, reverse=way == "desc"), (sort, way)
    operations = Counter(p["operation"] for p in pages)
    for operation, count in operations.items():
        assert fetch(f"/audit/proofs?operation={operation}")["total"] == count
    middle = sorted(row["confirmed_at"] for row in rows)[len(rows) // 2]
    text = middle.isoformat().replace("+00:00", "Z")
    after, before = (fetch(f"/audit/proofs?{side}={text}")["total"] for side in ("start", "end"))
    assert after == sum(row["confirmed_at"] >= middle for row in rows) and after + before == len(rows)
    for bad in ("sort=toString", "digest=abc", "state=VERIFIED", "limit=0", "scope=x"):
        assert call(API, f"/audit/proofs?{bad}")[0] == 422, bad


def main():
    web3, manifest, contracts = lab_chain()
    registry = contracts["AuditRegistry"]
    first_block = manifest["contracts"]["AuditRegistry"]["block_number"]
    with read_only_database() as db:
        rows = db.execute("SELECT p.*, a.event_id FROM audit_proofs p JOIN alerts a USING (alert_id)").fetchall()
        alerts = {r["alert_id"]: r for r in db.execute("SELECT * FROM alerts").fetchall()}
        events = {r["event_id"]: r for r in db.execute("SELECT * FROM transactions").fetchall()}
        db_before = tables(db)
    files_before, block = files(), web3.eth.block_number
    issuer = registry.functions.getProof(rows[0]["alert_id"]).call()[2]
    nonce = web3.eth.get_transaction_count(issuer)

    # The folder also holds old test reports, which no endpoint may serve.
    evidence = {f"0x{path.stem}" for path in ROOT.glob("*.json") if re.fullmatch("[0-9a-f]{64}", path.stem)}
    assert evidence == {row["alert_id"] for row in rows}
    with ThreadPoolExecutor(4) as pool:
        contents = list(
            pool.map(
                lambda row: reconcile(
                    row, alerts[row["alert_id"]], events[row["event_id"]], web3, registry, first_block
                ),
                rows,
            )
        )
    summary = fetch("/audit/summary")
    waits = [(r["confirmed_at"] - r["submitted_at"]).total_seconds() * 1000 for r in rows]
    assert summary["total"] == summary["states"]["CONFIRMED"] == summary["canonical"] == len(rows)
    assert summary["total_gas"] == sum(r["gas_used"] for r in rows)
    assert abs(summary["submission_to_confirmation_ms"]["mean"] - sum(waits) / len(waits)) < 0.01
    check_list(rows)
    operations = {}
    for row, raw in zip(rows, contents):
        operations.setdefault(json.loads(raw)["operation"], (row["alert_id"], raw))
    results = {name: experiments(*sample) for name, sample in operations.items()}
    refused = security(rows[0]["alert_id"], rows[1]["alert_id"], contents[0])

    # Nothing may have changed: no block, no transaction, no record, no evidence byte.
    assert web3.eth.block_number == block
    assert web3.eth.get_transaction_count(issuer) == nonce
    assert files() == files_before
    with read_only_database() as db:
        assert tables(db) == db_before
    print(json.dumps({
        "status": "ok", "reconciled_proofs": len(rows), "total_gas": summary["total_gas"],
        "experiments": results, "hostile_paths_refused": refused,
        "chain_height": block, "unchanged_tables": list(db_before), "unchanged_files": len(files_before),
    }, indent=2))


if __name__ == "__main__":
    main()
