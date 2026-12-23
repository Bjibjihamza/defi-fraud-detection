"""Read-only view of the running deployment: topology, live observations and stored timings.

Nothing here reads Docker. Service states come from checks that the API can make itself: a
request, a query, broker metadata, or the database session that each worker keeps open.
"""

import json
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.request import urlopen

import psycopg
from confluent_kafka import ConsumerGroupTopicPartitions, KafkaException, TopicPartition
from confluent_kafka.admin import AdminClient, OffsetSpec
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import AwareDatetime, BaseModel
from requests.exceptions import RequestException
from web3 import Web3
from web3.exceptions import BlockNotFound, Web3Exception

from backend import audit_explorer, store
from backend.schemas import Address, Checkpoint, EventID, Hash, Versioned
from backend.topology import EDGES, HEARTBEAT, MONITORED_GROUPS, NODES, ROLES, TOPICS
from ingestion.runtime import kafka_config, schema, settings, topic
from simulator.local_chain import (
    CHAIN_ID,
    RPC_URL,
    connect,
    deployment_path,
    identifier,
    load_deployment,
)

LOG = logging.getLogger(__name__)
DEPLOYMENT = Path(__file__).with_name("deployment.json")
FRONTENDS = {
    "sentinel": "http://sentinel:8080/__sentinel_health",
    "dashboard": "http://dashboard:8501/_stcore/health",
}
TIMEOUT = 2  # Seconds for one broker, RPC or HTTP request.
DEADLINE = 6  # Seconds for all checks together. Nginx stops waiting after 12.
REUSE = 2  # Seconds during which several viewers share one set of checks.
P95_SAMPLES = 20

State = Literal["HEALTHY", "DEGRADED", "UNAVAILABLE", "UNKNOWN", "STALE"]
Kind = Literal[
    "HTTP", "RPC", "DATABASE", "FILE", "KAFKA_PRODUCE", "KAFKA_CONSUME", "BLOCKCHAIN_WRITE"
]


def uncached(response: Response):
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/infrastructure", tags=["Infrastructure"], dependencies=[Depends(uncached)]
)


class Port(BaseModel):
    host: str
    published: int
    target: int


class Mount(BaseModel):
    type: Literal["bind", "volume"]
    source: str
    target: str
    read_only: bool


class HealthCheck(BaseModel):
    interval_seconds: int | None
    timeout_seconds: int | None
    retries: int | None


class Container(BaseModel):
    kind: Literal["SERVICE", "JOB", "TOOL"]
    image: str | None
    networks: list[str]
    ports: list[Port]
    mounts: list[Mount]
    restart: str | None
    starts_after: dict[str, str]
    health_check: HealthCheck | None


class DockerNetwork(BaseModel):
    driver: str
    internal: bool


class Node(BaseModel):
    id: str
    label: str
    group: str
    kind: str
    role: str
    parent: str | None
    service: bool


class Edge(BaseModel):
    id: str
    source: str
    target: str
    kind: Kind
    label: str
    detail: str
    code: str
    two_way: bool


class Contract(BaseModel):
    address: Address
    block_number: int


class Topology(Versioned):
    nodes: list[Node]
    edges: list[Edge]
    containers: dict[str, Container]
    networks: dict[str, DockerNetwork]
    volumes: list[str]
    chain_id: int
    contracts: dict[str, Contract] | None
    collector_confirmations: int | None
    audit_confirmations: int | None


class Source(BaseModel):
    """One check made by the API."""

    ok: bool
    observed_at: AwareDatetime
    last_success_at: AwareDatetime | None
    elapsed_ms: float | None
    error: str | None


class ServiceState(BaseModel):
    state: State
    reason: str
    basis: str
    observed_at: AwareDatetime
    last_healthy_at: AwareDatetime | None
    last_activity_at: AwareDatetime | None = None


class Chain(BaseModel):
    chain_id: int
    latest_block: int
    latest_block_hash: Hash
    latest_block_timestamp: AwareDatetime
    client_version: str
    deployment_verified: bool


class Partition(BaseModel):
    partition: int
    has_leader: bool
    start_offset: int | None
    end_offset: int | None


class TopicState(BaseModel):
    name: str
    stream: str | None
    partitions: list[Partition]


class GroupPartition(BaseModel):
    topic: str
    partition: int
    committed_offset: int | None
    end_offset: int | None
    lag: int | None


class Group(BaseModel):
    service: str
    group_id: str
    state: str | None
    members: int | None
    partitions: list[GroupPartition]
    lag: int | None


class Kafka(BaseModel):
    brokers: int
    topics: list[TopicState]
    internal_topics: list[str]
    groups: list[Group]
    other_groups: list[str] | None


class Outbox(BaseModel):
    topic: str
    stored: int
    pending: int
    oldest_pending_at: AwareDatetime | None
    last_sent_at: AwareDatetime | None


class Stage(BaseModel):
    """Cumulative stored records of one step, separate from work that is still waiting."""

    id: str
    count: int
    pending: int | None
    last_at: AwareDatetime | None
    last_event_id: EventID | None


class Database(BaseModel):
    version: str
    started_at: AwareDatetime
    migrations: list[str]
    records: dict[str, int]
    outbox: list[Outbox]
    rejected: int
    checkpoint: Checkpoint | None
    severities: dict[Literal["NORMAL", "ELEVATED", "CRITICAL"], int]
    model_versions: dict[str, int]
    thresholds: list[tuple[float, float]]
    proofs: dict[audit_explorer.AnchorState, int]
    retryable_proofs: int
    jobs: dict[Literal["QUEUED", "RUNNING", "SUCCEEDED", "FAILED"], int]


class Status(Versioned):
    measured_at: AwareDatetime
    api_started_at: AwareDatetime
    sources: dict[Literal["postgres", "kafka", "anvil", "sentinel", "dashboard"], Source]
    services: dict[str, ServiceState]
    chain: Chain | None
    kafka: Kafka | None
    database: Database | None
    stages: list[Stage] | None


class Timing(BaseModel):
    id: str
    section: Literal["STEP", "TOTAL", "RELAY"]
    title: str
    start: str
    end: str
    population: str
    note: str | None
    count: int
    minimum_ms: float | None
    median_ms: float | None
    mean_ms: float | None
    p95_ms: float | None
    maximum_ms: float | None
    first_at: AwareDatetime | None
    last_at: AwareDatetime | None


class Performance(Versioned):
    measured_at: AwareDatetime
    p95_minimum_samples: int = P95_SAMPLES
    timings: list[Timing]
    gas_used: audit_explorer.Statistics
    total_gas: int


@lru_cache(maxsize=1)
def deployment():
    return json.loads(DEPLOYMENT.read_text())


def confirmations(name):
    value = os.environ.get(name)
    return int(value) if value and value.isdecimal() else None


def contracts():
    try:
        manifest = json.loads(deployment_path(identifier(settings())).read_text())
        return {
            name: {"address": item["address"], "block_number": item["block_number"]}
            for name, item in manifest["contracts"].items()
        }
    except (OSError, ValueError, KeyError, TypeError):
        return None


@router.get("/topology", response_model=Topology)
def topology():
    facts = deployment()
    return {
        "nodes": [
            item | {"id": name, "service": name in facts["services"]}
            for name, item in NODES.items()
        ],
        "edges": EDGES,
        "containers": facts["services"],
        "networks": facts["networks"],
        "volumes": facts["volumes"],
        "chain_id": CHAIN_ID,
        "contracts": contracts(),
        "collector_confirmations": confirmations("CHAIN_CONFIRMATIONS"),
        "audit_confirmations": confirmations("AUDIT_CONFIRMATIONS"),
    }


def read_chain():
    provider = Web3.HTTPProvider(
        RPC_URL, request_kwargs={"timeout": TIMEOUT}, exception_retry_configuration=None
    )
    web3 = connect(provider)
    block = web3.eth.get_block("latest")
    try:
        load_deployment(web3, identifier(settings()))
        verified = True
    except (OSError, ValueError, KeyError, RuntimeError, BlockNotFound):
        verified = False
    return {
        "chain_id": CHAIN_ID,  # connect() refuses any other chain.
        "latest_block": block.number,
        "latest_block_hash": Web3.to_hex(block.hash),
        "latest_block_timestamp": datetime.fromtimestamp(block.timestamp, UTC),
        "client_version": web3.client_version,
        "deployment_verified": verified,
    }


@lru_cache(maxsize=1)
def admin():
    """Metadata client only. It joins no group and commits no offset."""
    return AdminClient(kafka_config())


def settle(future, read):
    """One missing answer leaves one value unavailable, not the whole view."""
    try:
        return read(future.result(timeout=TIMEOUT))
    except (KafkaException, TimeoutError):
        return None


def read_kafka():
    client = admin()
    metadata = client.list_topics(timeout=TIMEOUT)
    streams = {topic(name): name for name in TOPICS}
    visible = {
        name: item for name, item in metadata.topics.items() if not name.startswith("__")
    }
    places = [
        TopicPartition(name, number)
        for name, item in sorted(visible.items())
        for number in sorted(item.partitions)
    ]
    first, last, listing, described, committed = {}, {}, None, {}, {}
    if places:
        first = client.list_offsets(
            {place: OffsetSpec.earliest() for place in places}, request_timeout=TIMEOUT
        )
        last = client.list_offsets(
            {place: OffsetSpec.latest() for place in places}, request_timeout=TIMEOUT
        )
    names = {service: topic(group) for service, (group, _) in MONITORED_GROUPS.items()}
    listing = client.list_consumer_groups(request_timeout=TIMEOUT)
    described = client.describe_consumer_groups(
        list(names.values()), request_timeout=TIMEOUT
    )
    for service, (_, inputs) in MONITORED_GROUPS.items():
        request = ConsumerGroupTopicPartitions(
            names[service], [TopicPartition(topic(name), 0) for name in inputs]
        )
        committed |= client.list_consumer_group_offsets(
            [request], request_timeout=TIMEOUT
        )

    start = {(p.topic, p.partition): settle(f, lambda r: r.offset) for p, f in first.items()}
    end = {(p.topic, p.partition): settle(f, lambda r: r.offset) for p, f in last.items()}
    groups = []
    for service, group_id in names.items():
        about = settle(described[group_id], lambda r: (r.state.name, len(r.members)))
        partitions = []
        for part in settle(committed[group_id], lambda r: r.topic_partitions) or []:
            place = part.topic, part.partition
            position = part.offset if part.error is None and part.offset >= 0 else None
            known = position is not None and end.get(place) is not None
            partitions.append(
                {
                    "topic": part.topic,
                    "partition": part.partition,
                    "committed_offset": position,
                    "end_offset": end.get(place),
                    "lag": max(0, end[place] - position) if known else None,
                }
            )
        lags = [item["lag"] for item in partitions]
        complete = len(lags) == len(MONITORED_GROUPS[service][1]) and None not in lags
        groups.append(
            {
                "service": service,
                "group_id": group_id,
                "state": about and about[0],
                "members": about and about[1],
                "partitions": partitions,
                "lag": sum(lags) if complete else None,
            }
        )
    found = settle(listing, lambda r: sorted(item.group_id for item in r.valid))
    return {
        "brokers": len(metadata.brokers),
        "topics": [
            {
                "name": name,
                "stream": streams.get(name),
                "partitions": [
                    {
                        "partition": number,
                        "has_leader": item.error is None and part.leader >= 0,
                        "start_offset": start.get((name, number)),
                        "end_offset": end.get((name, number)),
                    }
                    for number, part in sorted(item.partitions.items())
                ],
            }
            for name, item in sorted(
                visible.items(),
                key=lambda pair: (
                    list(TOPICS).index(streams[pair[0]]) if pair[0] in streams else 99,
                    pair[0],
                ),
            )
        ],
        "internal_topics": sorted(set(metadata.topics) - set(visible)),
        "groups": groups,
        "other_groups": None if found is None else sorted(set(found) - set(names.values())),
    }


# This shows that a process lives, not that it handles every message correctly.
# Each worker keeps a named advisory lock for as long as its process runs, and queries the
# database several times per second. Query texts and client addresses are not read.
WORKERS = """
    SELECT r.service, a.pid IS NOT NULL AS held, a.backend_start,
           greatest(a.query_start,a.state_change) AS last_activity,
           extract(epoch FROM clock_timestamp()-greatest(a.query_start,a.state_change))::float8 AS age
    FROM unnest(%s::text[],%s::text[]) r(service,lock_name)
    LEFT JOIN pg_locks l ON l.locktype='advisory' AND l.granted AND l.objsubid=1
         AND l.database=(SELECT oid FROM pg_database WHERE datname=current_database())
         AND ((l.classid::bigint<<32)|l.objid::bigint)=hashtext(r.lock_name)::bigint
    LEFT JOIN pg_stat_activity a USING (pid)
"""
STAGES = f"""
    WITH scored AS (SELECT * FROM ({store.PREDICTIONS}) p WHERE p.canonical),
         raised AS (SELECT * FROM ({store.ALERTS}) a WHERE a.canonical),
         proofs AS (SELECT ap.*, r.event_id FROM audit_proofs ap JOIN raised r USING (alert_id)),
         staged AS (SELECT o.*, t.event_id FROM outbox o JOIN transactions t
                    ON o.message_id=concat('onchain:',t.event_id,':',t.revision)),
         receipts AS (SELECT l.receipt_at, t.event_id FROM lab_steps l
                      LEFT JOIN transactions t USING (tx_hash,block_hash) WHERE l.state='MINED'),
         joined AS (SELECT e.*, t.received_at FROM enriched_transactions e JOIN transactions t USING (event_id)),
         waiting AS (SELECT count(*) AS n FROM transactions t WHERE NOT EXISTS
                     (SELECT 1 FROM enriched_transactions e WHERE e.event_id=t.event_id))
    SELECT * FROM (VALUES
      ('execution', (SELECT count(*) FROM receipts), NULL::bigint,
        (SELECT row(receipt_at,event_id)::text FROM receipts ORDER BY receipt_at DESC LIMIT 1)),
      ('collection', (SELECT count(*) FROM staged),
        (SELECT count(*) FROM outbox WHERE topic=%(onchain)s AND sent_at IS NULL),
        (SELECT row(created_at,event_id)::text FROM staged ORDER BY created_at DESC LIMIT 1)),
      ('ingestion', (SELECT count(*) FROM transactions), NULL,
        (SELECT row(received_at,event_id)::text FROM transactions ORDER BY received_at DESC LIMIT 1)),
      ('correlation', (SELECT count(*) FROM joined WHERE NOT context_missing), (SELECT n FROM waiting),
        (SELECT row(enriched_at,event_id)::text FROM joined WHERE NOT context_missing ORDER BY enriched_at DESC LIMIT 1)),
      ('features', (SELECT count(*) FROM joined), (SELECT n FROM waiting),
        (SELECT row(enriched_at,event_id)::text FROM joined ORDER BY enriched_at DESC LIMIT 1)),
      ('inference', (SELECT count(*) FROM scored),
        (SELECT count(*) FROM joined j WHERE NOT EXISTS (SELECT 1 FROM scored s WHERE s.event_id=j.event_id)),
        (SELECT row(scored_at,event_id)::text FROM scored ORDER BY scored_at DESC LIMIT 1)),
      ('alert', (SELECT count(*) FROM raised), NULL,
        (SELECT row(raised_at,event_id)::text FROM raised ORDER BY raised_at DESC LIMIT 1)),
      ('evidence', (SELECT count(*) FROM proofs WHERE evidence_at IS NOT NULL),
        (SELECT count(*) FROM raised r WHERE severity='CRITICAL' AND NOT EXISTS
          (SELECT 1 FROM proofs p WHERE p.alert_id=r.alert_id AND p.evidence_at IS NOT NULL)),
        (SELECT row(evidence_at,event_id)::text FROM proofs WHERE evidence_at IS NOT NULL ORDER BY evidence_at DESC LIMIT 1)),
      ('anchoring', (SELECT count(*) FROM proofs WHERE status='CONFIRMED' AND anchor_orphaned_at IS NULL),
        (SELECT count(*) FROM raised r WHERE severity='CRITICAL' AND NOT EXISTS
          (SELECT 1 FROM proofs p WHERE p.alert_id=r.alert_id AND p.status='CONFIRMED' AND p.anchor_orphaned_at IS NULL)),
        (SELECT row(confirmed_at,event_id)::text FROM proofs WHERE status='CONFIRMED' ORDER BY confirmed_at DESC LIMIT 1))
    ) stage(id,count,pending,latest)
"""
RECORDS = (
    "transactions sessions enriched_transactions predictions alerts audit_proofs audit_attempts"
    " collected_blocks orphaned_transactions wallets loans simulation_runs lab_steps"
).split()


def pairs(db, query, params=()):
    return {row["key"]: row["n"] for row in db.execute(query, params)}


def latest(value):
    """Split the text form of a (timestamp, event ID) row. An event ID holds no comma."""
    if value is None:
        return {"last_at": None, "last_event_id": None}
    moment, _, event = value.strip("()").rpartition(",")
    return {
        "last_at": datetime.fromisoformat(moment.strip('"')),
        "last_event_id": event or None,
    }


def read_database():
    with store.snapshot() as db:
        workers = {
            row.pop("service"): row
            for row in db.execute(
                WORKERS, (list(ROLES), [f"{schema()}:{role}" for role in ROLES.values()])
            )
        }
        stages = [
            {key: row[key] for key in ("id", "count", "pending")} | latest(row["latest"])
            for row in db.execute(STAGES, {"onchain": topic("transactions.onchain")})
        ]
        predictions = f"FROM ({store.PREDICTIONS}) p WHERE canonical"
        facts = {
            "version": db.execute("SHOW server_version").fetchone()["server_version"],
            "started_at": db.execute("SELECT pg_postmaster_start_time() AS t").fetchone()["t"],
            "migrations": [
                row["version"]
                for row in db.execute("SELECT version FROM schema_migrations ORDER BY version")
            ],
            "records": db.execute(
                "SELECT " + ",".join(f"(SELECT count(*) FROM {name}) AS {name}" for name in RECORDS)
            ).fetchone(),
            "outbox": db.execute(
                "SELECT topic,count(*) AS stored,count(*) FILTER (WHERE sent_at IS NULL) AS pending,"
                "min(created_at) FILTER (WHERE sent_at IS NULL) AS oldest_pending_at,"
                "max(sent_at) AS last_sent_at FROM outbox GROUP BY topic ORDER BY topic"
            ).fetchall(),
            "rejected": db.execute("SELECT count(*) AS n FROM rejected_messages").fetchone()["n"],
            "checkpoint": db.execute(
                "SELECT scanned_block,published_block,revision FROM checkpoints "
                "JOIN stream_config USING (chain_id,contract_address)"
            ).fetchone(),
            "severities": dict.fromkeys(("NORMAL", "ELEVATED", "CRITICAL"), 0)
            | pairs(db, f"SELECT severity AS key,count(*) AS n {predictions} GROUP BY 1"),
            "model_versions": pairs(
                db, f"SELECT model_version AS key,count(*) AS n {predictions} GROUP BY 1"
            ),
            "thresholds": [
                (row["elevated_threshold"], row["critical_threshold"])
                for row in db.execute(
                    f"SELECT DISTINCT elevated_threshold,critical_threshold {predictions}"
                )
            ],
            "proofs": pairs(
                db, f"SELECT state AS key,count(*) AS n FROM ({audit_explorer.RECORDS}) r GROUP BY 1"
            ),
            "retryable_proofs": db.execute(
                "SELECT count(*) AS n FROM audit_proofs WHERE status<>'CONFIRMED' AND retryable"
            ).fetchone()["n"],
            "jobs": dict.fromkeys(("QUEUED", "RUNNING", "SUCCEEDED", "FAILED"), 0)
            | pairs(db, "SELECT status AS key,count(*) AS n FROM simulation_runs GROUP BY 1"),
        }
    return {"workers": workers, "stages": stages, "facts": facts}


def read_page(url):
    with urlopen(url, timeout=TIMEOUT) as reply:
        return reply.status == 200


ERRORS = (OSError, RuntimeError, ValueError, KeyError, KafkaException, psycopg.Error, RequestException, Web3Exception)  # fmt: skip


class Check:
    """Runs one read at a time. A read that hangs cannot pile up behind later requests."""

    def __init__(self, read):
        self.read, self.running, self.last_success = read, None, None

    def run(self):
        started = time.perf_counter()
        value = self.read()
        return value, (time.perf_counter() - started) * 1000, datetime.now(UTC)

    def start(self, pool):
        if self.running is None or self.running.done():
            self.running = pool.submit(self.run)
        return self.running

    def result(self):
        source = {"ok": False, "observed_at": datetime.now(UTC), "elapsed_ms": None}
        value = None
        if not self.running.done():
            source["error"] = "No answer within the time limit"
        elif error := self.running.exception():
            if not isinstance(error, ERRORS):
                raise error
            LOG.warning("infrastructure_check_failed error=%s", type(error).__name__)
            refused = isinstance(error, RuntimeError)
            source["error"] = "Unexpected answer" if refused else "Not reachable"
        else:
            value, elapsed, at = self.running.result()
            self.last_success = at
            source |= {"ok": True, "observed_at": at, "elapsed_ms": elapsed, "error": None}
        return value, source | {"last_success_at": self.last_success}


class Observer:
    def __init__(self):
        self.lock = threading.Lock()
        self.pool = ThreadPoolExecutor(max_workers=5, thread_name_prefix="observe")
        self.started = datetime.now(UTC)
        self.checks = {
            "postgres": Check(lambda: read_database()),
            "kafka": Check(lambda: read_kafka()),
            "anvil": Check(lambda: read_chain()),
            **{name: Check(lambda url=url: read_page(url)) for name, url in FRONTENDS.items()},
        }
        self.healthy = {}
        self.saved = None

    def status(self):
        with self.lock:  # Simultaneous viewers wait for the same result.
            if self.saved is None or time.monotonic() - self.saved[0] >= REUSE:
                self.saved = None
                self.saved = time.monotonic(), self.observe()
            return self.saved[1]

    def observe(self):
        wait([check.start(self.pool) for check in self.checks.values()], timeout=DEADLINE)
        values, sources = {}, {}
        for name, check in self.checks.items():
            values[name], sources[name] = check.result()
        services = assess(values, sources)
        for name, item in services.items():
            if item["state"] == "HEALTHY":
                self.healthy[name] = item["observed_at"]
            item["last_healthy_at"] = self.healthy.get(name)
        database = values["postgres"]
        return {
            "measured_at": datetime.now(UTC),
            "api_started_at": self.started,
            "sources": sources,
            "services": services,
            "chain": values["anvil"],
            "kafka": values["kafka"],
            "database": database and database["facts"],
            "stages": database and database["stages"],
        }


def assess(values, sources):
    """Turn observations into states. A service without evidence is unknown, never healthy."""

    def item(state, reason, basis, source, activity=None):
        return {
            "state": state,
            "reason": reason,
            "basis": basis,
            "observed_at": sources[source]["observed_at"] if source else datetime.now(UTC),
            "last_activity_at": activity,
        }

    services = {"api": item("HEALTHY", "Answered this request.", "This response", None)}
    for name in FRONTENDS:
        services[name] = item(
            "HEALTHY" if values[name] else "UNAVAILABLE",
            "Its health page answered." if values[name] else f"{sources[name]['error'] or 'Unexpected answer'}.",
            "HTTP health page",
            name,
        )

    chain = values["anvil"]
    if chain is None:
        wrong = sources["anvil"]["error"] == "Unexpected answer"
        reason = f"It does not answer as Anvil on chain {CHAIN_ID}." if wrong else f"{sources['anvil']['error']}."
        services["anvil"] = item("DEGRADED" if wrong else "UNAVAILABLE", reason, "RPC request", "anvil")
    elif not chain["deployment_verified"]:
        services["anvil"] = item("DEGRADED", "RPC answers, but the recorded contracts were not confirmed.", "RPC request", "anvil")
    else:
        services["anvil"] = item("HEALTHY", "RPC answers and the recorded contracts exist.", "RPC request", "anvil")

    kafka = values["kafka"]
    if kafka is None:
        services["kafka"] = item("UNAVAILABLE", f"{sources['kafka']['error']}.", "Broker metadata", "kafka")
    else:
        ready = {
            entry["stream"]
            for entry in kafka["topics"]
            if entry["partitions"] and all(part["has_leader"] for part in entry["partitions"])
        }
        missing = [name for name in TOPICS if name not in ready]
        services["kafka"] = (
            item("DEGRADED", f"No active partition for {', '.join(missing)}.", "Broker metadata", "kafka")
            if missing
            else item("HEALTHY", "The broker answers and every pipeline topic has a leader.", "Broker metadata", "kafka")
        )

    database = values["postgres"]
    services["postgres"] = (
        item("UNAVAILABLE", f"{sources['postgres']['error']}.", "Read-only query", "postgres")
        if database is None
        else item("HEALTHY", "Read-only queries succeed.", "Read-only query", "postgres")
    )
    groups = {group["service"]: group for group in kafka["groups"]} if kafka else {}
    for name in ROLES:
        basis = "Process liveness: database lock and queries" + (", consumer group" if name in MONITORED_GROUPS else "")
        if database is None:
            services[name] = item("UNKNOWN", "PostgreSQL could not be read, so its session cannot be checked.", basis, "postgres")
            continue
        worker = database["workers"][name]
        state, reason = "HEALTHY", "Its process is running and querying the database."
        if not worker["held"]:
            state, reason = "UNAVAILABLE", "No running process holds its database lock."
        elif worker["age"] >= HEARTBEAT:
            state, reason = "STALE", f"Its session is open but silent for more than {HEARTBEAT} seconds."
        elif name in MONITORED_GROUPS:
            group = groups.get(name)
            if group is None:
                state, reason = "DEGRADED", "Its process is running, but Kafka does not answer."
            elif group["state"] is None:
                state, reason = "UNKNOWN", "Its process is running, but its consumer group could not be read."
            elif group["state"] != "STABLE" or not group["members"]:
                state, reason = "DEGRADED", "Its process is running, but it is not a settled consumer group member."
            else:
                reason = "Its process is running and its consumer group is stable."
        services[name] = item(state, reason, basis, "postgres", worker["last_activity"])
    return services  # fmt: skip


OBSERVER = Observer()


@router.get("/status", response_model=Status)
def status():
    return OBSERVER.status()


LAB = """lab_steps l JOIN transactions t USING (tx_hash,block_hash)"""
TIMINGS = [
    # id, section, title, start, end, population, note, first time, last time, source
    ("submit_receipt", "STEP", "Transaction confirmation", "Runner submitted the transaction", "Runner received the receipt",
     "Lab transactions", None, "l.submitted_at", "l.receipt_at", "lab_steps l WHERE l.state='MINED'"),
    ("receipt_collected", "STEP", "Event collection", "Runner received the receipt", "Collector stored the event",
     "Lab transactions", "Both processes poll, so the collector can be first. Such a value is negative.",
     "l.receipt_at", "o.created_at", f"{LAB} JOIN outbox o ON o.message_id=concat('onchain:',t.event_id,':',t.revision)"),
    ("collected_received", "STEP", "Delivery to the enricher", "Collector stored the event", "Enricher stored the event",
     "Current events", "Includes the outbox and Kafka. The slowest events were waiting when the pipeline was first started.", "o.created_at", "t.received_at",
     "transactions t JOIN outbox o ON o.message_id=concat('onchain:',t.event_id,':',t.revision)"),
    ("enrichment", "STEP", "Correlation and features", "Enricher stored the event", "Features stored",
     "Current events", "Correlation has no time of its own. This includes the wait for the session, up to its deadline.",
     "t.received_at", "e.enriched_at", "transactions t JOIN enriched_transactions e USING (event_id)"),
    ("scoring", "STEP", "Delivery to a prediction", "Features stored", "Prediction stored",
     "Events enriched after the first prediction", "Includes the outbox and Kafka. Earlier events waited for the ML worker to be deployed and are left out.",
     "p.upstream_enriched_at", "p.scored_at",
     f"({store.PREDICTIONS}) p WHERE p.canonical AND p.upstream_enriched_at >= (SELECT min(scored_at) FROM predictions)"),
    ("inference", "STEP", "Model inference", "Model called", "Model returned", "Current predictions",
     "Measured inside the worker, without database or Kafka time.", None, "p.scored_at", f"({store.PREDICTIONS}) p WHERE p.canonical"),
    ("alert_proof", "STEP", "Alert to confirmed proof", "Alert stored", "Proof confirmed", "Confirmed proofs", None,
     "r.raised_at", "r.confirmed_at", f"({audit_explorer.RECORDS}) r WHERE r.state='CONFIRMED'"),
    ("anchor_receipt", "STEP", "Anchor confirmation", "Worker submitted the anchor", "Worker received the receipt", "Confirmed proofs", None,
     "r.submitted_at", "r.receipt_observed_at", f"({audit_explorer.RECORDS}) r WHERE r.state='CONFIRMED'"),
    ("total_scored", "TOTAL", "Submission to prediction", "Runner submitted the transaction", "Prediction stored", "Lab transactions", None,
     "l.submitted_at", "p.scored_at", f"{LAB} JOIN ({store.PREDICTIONS}) p ON (p.event_id,p.revision)=(t.event_id,t.revision) AND p.canonical"),
    ("total_proof", "TOTAL", "Submission to confirmed proof", "Runner submitted the transaction", "Proof confirmed",
     "Lab transactions with a critical alert", None, "l.submitted_at", "r.confirmed_at",
     f"{LAB} JOIN ({audit_explorer.RECORDS}) r ON (r.event_id,r.revision)=(t.event_id,t.revision) AND r.state='CONFIRMED'"),
]  # fmt: skip


@router.get("/performance", response_model=Performance)
def performance():
    def measure(db, value, moment, source, params=()):
        row = db.execute(
            f"""
            SELECT count(v) AS count,min(v) AS minimum_ms,max(v) AS maximum_ms,avg(v) AS mean_ms,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY v) AS median_ms,
                   percentile_cont(0.95) WITHIN GROUP (ORDER BY v) AS p95_ms,
                   min(at) FILTER (WHERE v IS NOT NULL) AS first_at,
                   max(at) FILTER (WHERE v IS NOT NULL) AS last_at
            FROM (SELECT ({value})::float8 AS v,{moment} AS at FROM {source}) sample
            """,
            params,
        ).fetchone()
        return row | ({} if row["count"] >= P95_SAMPLES else {"p95_ms": None})

    timings = []
    names = "id section title start end population note".split()
    with store.snapshot() as db:
        for *about, first, last, source in TIMINGS:
            value = f"extract(epoch FROM {last}-{first})*1000" if first else "p.scoring_ms"
            timings.append(
                dict(zip(names, about, strict=True)) | measure(db, value, last, source)
            )
        for name, label in TOPICS.items():
            timings.append(
                {
                    "id": f"relay:{name}",
                    "section": "RELAY",
                    "title": label,
                    "start": "Message stored in the outbox",
                    "end": "Kafka acknowledged it",
                    "population": f"Messages sent to {name}",
                    "note": None,
                }
                | measure(
                    db,
                    "extract(epoch FROM sent_at-created_at)*1000",
                    "sent_at",
                    "outbox WHERE topic=%s AND sent_at IS NOT NULL",
                    (topic(name),),
                )
            )
    audited = audit_explorer.summary()
    return {
        "measured_at": datetime.now(UTC),
        "timings": timings,
        "gas_used": audited["gas_used"],
        "total_gas": audited["total_gas"],
    }
