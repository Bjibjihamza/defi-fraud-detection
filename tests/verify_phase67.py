"""Compare the infrastructure API with independent reads of every source. Read-only.

Run with tests/verify_live.sh api verify_phase67. Only GET requests are sent, except refused ones.
Kafka is read through its metadata. No consumer is created and no offset is committed.
"""

import json
import os
import statistics
import time

from confluent_kafka import ConsumerGroupTopicPartitions, TopicPartition
from confluent_kafka.admin import AdminClient, OffsetSpec
from web3 import Web3

from ingestion.runtime import kafka_config
from simulator.local_chain import RPC_URL
from tests.database_access import read_only_database
from tests.verify_phase65 import API, PROXY, call, fetch, tables

GROUPS = {
    "enricher": ("phase3-enricher-v1", ["transactions.onchain", "transactions.offchain"]),
    "ml-worker": ("phase5-inference-v1", ["transactions.enriched"]),
    "audit-worker": ("phase5-audit-v1", ["alerts.critical"]),
}
TOPICS = [name for _, names in GROUPS.values() for name in names]


def one(db, query, *params):
    return next(iter(db.execute(query, params).fetchone().values()))


def kafka_view(client):
    ends = client.list_offsets({TopicPartition(name, 0): OffsetSpec.latest() for name in TOPICS}, request_timeout=5)
    ends = {part.topic: future.result().offset for part, future in ends.items()}
    committed = {}
    for group, names in GROUPS.values():
        [future] = client.list_consumer_group_offsets(
            [ConsumerGroupTopicPartitions(group, [TopicPartition(name, 0) for name in names])], request_timeout=5
        ).values()
        committed |= {(group, part.topic): part.offset for part in future.result().topic_partitions}
    groups = sorted(item.group_id for item in client.list_consumer_groups(request_timeout=5).result().valid)
    return ends, committed, groups


def streaming(status, view):
    ends, committed, groups = view
    kafka = status["kafka"]
    assert {t["name"]: t["partitions"][0]["end_offset"] for t in kafka["topics"]} == ends
    assert all(len(t["partitions"]) == 1 and t["partitions"][0]["has_leader"] for t in kafka["topics"])
    found = {(g["group_id"], p["topic"]): p for g in kafka["groups"] for p in g["partitions"]}
    assert {key: part["committed_offset"] for key, part in found.items()} == committed
    assert all(part["lag"] == ends[topic] - committed[group, topic] for (group, topic), part in found.items())
    assert kafka["other_groups"] == [] and groups == sorted(group for group, _ in GROUPS.values())


def database(status, db):
    facts, stages = status["database"], {item["id"]: item for item in status["stages"]}
    for table, count in facts["records"].items():
        assert count == one(db, f"SELECT count(*) FROM {table}"), table
    assert facts["checkpoint"] == db.execute("SELECT scanned_block,published_block,revision FROM checkpoints").fetchone()
    assert sum(item["pending"] for item in facts["outbox"]) == one(db, "SELECT count(*) FROM outbox WHERE sent_at IS NULL")
    metadata = json.load(open("/workspace/model/metadata.json"))
    assert list(facts["model_versions"]) == ["random_forest-v2-2d1e66f40d4c"] and metadata["model_version"] in facts["model_versions"]
    assert facts["thresholds"] == [[95, 99]]
    metrics = fetch("/metrics")
    assert facts["severities"] == {level: metrics["severities"].get(level, 0) for level in ("NORMAL", "ELEVATED", "CRITICAL")}, metrics
    expected = {
        "execution": one(db, "SELECT count(*) FROM lab_steps WHERE receipt_at IS NOT NULL AND state='MINED'"),
        "collection": one(db, "SELECT count(*) FROM outbox WHERE topic='transactions.onchain'"),
        "ingestion": metrics["transactions"], "features": one(db, "SELECT count(*) FROM enriched_transactions"),
        "correlation": one(db, "SELECT count(*) FROM enriched_transactions WHERE NOT context_missing"),
        "inference": metrics["predictions"], "alert": metrics["alerts"], "anchoring": metrics["confirmed_proofs"],
        "evidence": one(db, "SELECT count(*) FROM audit_proofs WHERE evidence_at IS NOT NULL"),
    }  # fmt: skip
    assert {key: item["count"] for key, item in stages.items()} == expected, (stages, expected)
    summary = fetch("/audit/summary")
    assert facts["proofs"].get("CONFIRMED", 0) == summary["states"].get("CONFIRMED", 0) == stages["anchoring"]["count"], summary
    print("Stages", {key: item["count"] for key, item in stages.items()})


def chain(status):
    web3 = Web3(Web3.HTTPProvider(RPC_URL, request_kwargs={"timeout": 5}))
    block = web3.eth.get_block("latest")
    found = status["chain"]
    assert (found["chain_id"], found["latest_block"], found["latest_block_hash"]) == (web3.eth.chain_id, block.number, Web3.to_hex(block.hash))
    contracts = fetch("/infrastructure/topology")["contracts"]
    manifest = json.load(open("/workspace/data/deployments/phase2-reference.json"))["contracts"]
    assert {name: item["address"] for name, item in contracts.items()} == {name: item["address"] for name, item in manifest.items()}
    assert all(len(web3.eth.get_code(item["address"])) > 0 for item in contracts.values())


def timings(db):
    data = fetch("/infrastructure/performance")
    found = {item["id"]: item for item in data["timings"]}
    queries = {
        "submit_receipt": "SELECT submitted_at AS a,receipt_at AS b FROM lab_steps WHERE state='MINED'",
        "enrichment": "SELECT t.received_at AS a,e.enriched_at AS b FROM transactions t JOIN enriched_transactions e USING (event_id)",
        "alert_proof": "SELECT a.raised_at AS a,p.confirmed_at AS b FROM audit_proofs p JOIN alerts a USING (alert_id) WHERE p.status='CONFIRMED'",
        "relay:alerts.critical": "SELECT created_at AS a,sent_at AS b FROM outbox WHERE topic='alerts.critical'",
    }
    for name, query in queries.items():
        values = [(row["b"] - row["a"]).total_seconds() * 1000 for row in db.execute(query)]
        item = found[name]
        assert item["count"] == len(values), name
        for key, value in (("median_ms", statistics.median(values)), ("mean_ms", statistics.mean(values)), ("minimum_ms", min(values)), ("maximum_ms", max(values))):
            assert abs(item[key] - value) < 0.01, (name, key, item[key], value)
        position = 0.95 * (len(values) - 1)
        ordered, low = sorted(values), int(position)
        high = min(low + 1, len(values) - 1)
        assert abs(item["p95_ms"] - (ordered[low] + (ordered[high] - ordered[low]) * (position - low))) < 0.01, name
    summary = fetch("/audit/summary")
    assert data["gas_used"] == summary["gas_used"] and data["total_gas"] == summary["total_gas"]


def access():
    for path in ("topology", "status", "performance"):
        status, body, headers = call(PROXY, f"/infrastructure/{path}")
        assert status == 200 and headers["Cache-Control"] == "no-store", (path, status)
        text = body.decode()
        for name in ("POSTGRES_PASSWORD", "ANVIL_MNEMONIC", "PGPASSWORD", "DATABASE_URL"):
            assert not os.environ.get(name) or os.environ[name] not in text, name
        assert "docker.sock" not in text and "private" not in text.lower(), path
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            assert call(PROXY, f"/infrastructure/{path}", method)[0] in (403, 405), (method, path)
    for path in ("", "/", "/containers", "/status/..", "/restart", "/exec", "/logs", "/status/x", "/topology%2f..%2f..%2fopenapi.json", "/%2e%2e/docs"):
        assert call(PROXY, f"/infrastructure{path}")[0] in (400, 403, 404), path


def speed():
    samples = []
    for _ in range(6):
        time.sleep(2.05)  # Longer than the shared result is kept.
        started = time.perf_counter()
        fetch("/infrastructure/status", PROXY)
        samples.append((time.perf_counter() - started) * 1000)
    print(f"Status through Nginx: median {statistics.median(samples):.0f} ms, maximum {max(samples):.0f} ms")
    assert statistics.median(samples) < 2000


def main():
    client = AdminClient(kafka_config())
    before_kafka = kafka_view(client)
    with read_only_database() as db:
        before = tables(db)
        status = fetch("/infrastructure/status")
        assert all(source["ok"] for source in status["sources"].values()), status["sources"]
        states = {name: item["state"] for name, item in status["services"].items()}
        assert len(states) == 12 and set(states.values()) == {"HEALTHY"}, states
        streaming(status, before_kafka)
        database(status, db)
        chain(status)
        timings(db)
        access()
        speed()
        assert tables(db) == before
    assert kafka_view(client) == before_kafka
    print("12 services healthy. Kafka offsets and groups unchanged.", {name: row["n"] for name, row in before.items()}, "unchanged")


if __name__ == "__main__":
    main()
