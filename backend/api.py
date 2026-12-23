"""Local FastAPI interface for the persisted pipeline and predefined simulations."""

import logging
import os
from typing import Annotated, Literal
from uuid import UUID

import psycopg
from confluent_kafka import ConsumerGroupTopicPartitions, KafkaException, TopicPartition
from confluent_kafka.admin import AdminClient, OffsetSpec
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime
from requests.exceptions import RequestException
from starlette.middleware.trustedhost import TrustedHostMiddleware
from web3 import Web3
from web3.exceptions import Web3Exception

from audit.proof_generator import digest_hex
from audit.verifier import verify_evidence_bytes
from backend import (
    audit_explorer,
    investigation,
    lab_api,
    ml_quality,
    network,
    simulations,
    store,
)
from backend import schemas as api
from backend.audit_explorer import MAX_EVIDENCE
from ingestion.runtime import database, kafka_config, settings, topic
from simulator.local_chain import RPC_URL, connect, identifier, load_deployment

LOG = logging.getLogger(__name__)
MONITORED_GROUPS = {
    "enricher": (
        "phase3-enricher-v1",
        ("transactions.onchain", "transactions.offchain"),
    ),
    "ml-worker": ("phase5-inference-v1", ("transactions.enriched",)),
    "audit-worker": ("phase5-audit-v1", ("alerts.critical",)),
}
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=1_000_000)]
CanonicalFilter = Literal["canonical", "historical", "all"]

app = FastAPI(
    title="DeFi Monitoring API",
    version="1.0.0",
    description="Persisted local Anvil activity and experimental anomaly scores.",
    responses={
        503: {"model": api.ErrorMessage, "description": "Dependency unavailable"}
    },
)

app.add_middleware(
    TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "api"]
)


app.include_router(lab_api.router)
app.include_router(network.router)
app.include_router(investigation.router)
app.include_router(audit_explorer.router)
app.include_router(ml_quality.router)


@app.exception_handler(psycopg.Error)
def database_error(_request, error):
    LOG.warning("database_request_failed error=%s", type(error).__name__)
    return JSONResponse(
        status_code=503, content={"detail": "PostgreSQL is unavailable"}
    )


def local_chain():
    return connect(
        Web3.HTTPProvider(
            RPC_URL, request_kwargs={"timeout": 2}, exception_retry_configuration=None
        )
    )


def kafka_offsets(client):
    partitions = {
        name: [TopicPartition(topic(stream), 0) for stream in streams]
        for name, (_, streams) in MONITORED_GROUPS.items()
    }
    offsets = client.list_offsets(
        {part: OffsetSpec.latest() for parts in partitions.values() for part in parts},
        request_timeout=2,
    )
    groups = {}
    for name, (label, _) in MONITORED_GROUPS.items():
        group_id = topic(label)
        requests = [ConsumerGroupTopicPartitions(group_id, partitions[name])]
        groups[name] = client.list_consumer_group_offsets(requests, request_timeout=2)[
            group_id
        ]
    lag = dict.fromkeys(groups)
    for name, future in groups.items():
        try:
            committed = future.result(timeout=2).topic_partitions
            if len(committed) == len(partitions[name]) and all(
                part.error is None and part.offset >= 0 for part in committed
            ):
                lag[name] = sum(
                    max(0, offsets[part].result(timeout=2).offset - part.offset)
                    for part in committed
                )
        except (KafkaException, TimeoutError):
            continue
    return lag


@app.get("/live", include_in_schema=False)
def live():
    return {"status": "UP"}


@app.get("/health", response_model=api.Health, responses={503: {"model": api.Health}})
def health(response: Response):
    services = {
        name: {"status": "UP"}
        for name in ("api", "postgres", "kafka", "anvil", "simulation_runner")
    }
    network = latest_block = None
    try:
        with store.snapshot() as db:
            network = store.network(db)
            runner = db.execute(simulations.RUNNER_STATUS).fetchone()
            if not runner or not runner["healthy"]:
                services["simulation_runner"] = {
                    "status": "STALE",
                    "detail": "Runner heartbeat is stale",
                }
    except (psycopg.Error, RuntimeError):
        services["postgres"] = {"status": "UNAVAILABLE"}
        services["simulation_runner"] = {"status": "UNAVAILABLE"}
    kafka_lag = dict.fromkeys(MONITORED_GROUPS)
    try:
        kafka = AdminClient(kafka_config())
        metadata = kafka.list_topics(timeout=2)
        for name in (
            "transactions.onchain",
            "transactions.offchain",
            "transactions.enriched",
            "alerts.critical",
        ):
            entry = metadata.topics.get(topic(name))
            if (
                entry is None
                or entry.error
                or 0 not in entry.partitions
                or entry.partitions[0].leader < 0
            ):
                services["kafka"] = {
                    "status": "UNAVAILABLE",
                    "detail": f"{name} has no active partition",
                }
                break
        else:
            kafka_lag = kafka_offsets(kafka)
    except KafkaException:
        services["kafka"] = {"status": "UNAVAILABLE"}
    try:
        latest_block = local_chain().eth.block_number
    except (RequestException, Web3Exception, RuntimeError):
        services["anvil"] = {"status": "UNAVAILABLE"}
    degraded = any(value["status"] != "UP" for value in services.values())
    if degraded:
        response.status_code = 503
    return {
        "status": "DEGRADED" if degraded else "UP",
        "services": services,
        "network": network,
        "latest_block": latest_block,
        "kafka_lag": kafka_lag,
    }


@app.get("/metrics", response_model=api.Metrics)
def metrics():
    with store.snapshot() as db:
        return store.metrics(db)


def canonical_clauses(scope):
    if scope == "all":
        return []
    return ["canonical" if scope == "canonical" else "NOT canonical"]


@app.get("/transactions", response_model=api.Page[api.Transaction])
def transactions(
    limit: Limit = 50,
    offset: Offset = 0,
    wallet: api.Address | None = None,
    operation: api.Operation | None = None,
    chain_id: Annotated[int, Query(ge=1, lt=2**63)] | None = None,
    start: AwareDatetime | None = None,
    end: AwareDatetime | None = None,
    tx_hash: api.Hash | None = None,
    scope: CanonicalFilter = "canonical",
):
    if not api.valid_period(start, end):
        raise HTTPException(422, "start must be earlier than end")
    clauses, params = canonical_clauses(scope), []
    if wallet is not None:
        clauses.append("(actor=%s OR recipient=%s)")
        params.extend([wallet.lower()] * 2)
    for clause, value in (
        ("operation=%s", operation),
        ("chain_id=%s", chain_id),
        ("block_timestamp >= %s", start),
        ("block_timestamp < %s", end),
        ("tx_hash=%s", tx_hash),
    ):
        if value is not None:
            clauses.append(clause)
            params.append(value)
    with store.snapshot() as db:
        return store.page(
            db,
            store.TRANSACTIONS,
            clauses,
            params,
            "block_number DESC, tx_index DESC, log_index DESC, event_id, revision DESC",
            limit,
            offset,
        )


@app.get("/transactions/{event_id}", response_model=api.TransactionDetail)
def transaction_detail(
    event_id: api.EventID, revision: Annotated[int, Query(ge=0, lt=2**63)] | None = None
):
    with store.snapshot() as db:
        transaction = store.transaction(db, event_id, revision)
        if transaction is None:
            raise HTTPException(404, "Transaction revision was not found")
        predictions = db.execute(
            f"SELECT * FROM ({store.PREDICTIONS}) p WHERE event_id=%s AND revision=%s "
            "ORDER BY scored_at DESC,model_version",
            (event_id, transaction["revision"]),
        ).fetchall()
        features = None
        if transaction["canonical"]:
            features = db.execute(
                "SELECT features,context_missing,enriched_at FROM enriched_transactions WHERE event_id=%s",
                (event_id,),
            ).fetchone()
        if not features:
            features = {
                "features": predictions[0]["features"] if predictions else None,
                "context_missing": None,
                "enriched_at": None,
            }
        history = db.execute(
            "SELECT revision,block_hash,orphaned_at FROM orphaned_transactions "
            "WHERE event_id=%s ORDER BY revision DESC",
            (event_id,),
        ).fetchall()
        return features | {
            "transaction": transaction,
            "predictions": predictions,
            "orphaned_revisions": history,
        }


@app.get(
    "/transactions/{event_id}/predictions", response_model=api.Page[api.Prediction]
)
def prediction_history(event_id: api.EventID, limit: Limit = 50, offset: Offset = 0):
    with store.snapshot() as db:
        if store.transaction(db, event_id) is None:
            raise HTTPException(404, "Transaction was not found")
        return store.page(
            db,
            store.PREDICTIONS,
            ["event_id=%s"],
            [event_id],
            "revision DESC,scored_at DESC,model_version",
            limit,
            offset,
        )


@app.get("/alerts", response_model=api.Page[api.Alert])
def alerts(
    limit: Limit = 50,
    offset: Offset = 0,
    severity: api.AlertSeverity | None = None,
    status: Literal["active", "retracted", "all"] = "active",
    proof_status: api.ProofStatus | None = None,
):
    clauses = canonical_clauses(
        {"active": "canonical", "retracted": "historical", "all": "all"}[status]
    )
    params = []
    for column, value in (("severity", severity), ("proof_status", proof_status)):
        if value is not None:
            clauses.append(f"{column}=%s")
            params.append(value)
    with store.snapshot() as db:
        return store.page(
            db, store.ALERTS, clauses, params, "raised_at DESC,alert_id", limit, offset
        )


@app.get("/alerts/{alert_id}", response_model=api.AlertDetail)
def alert_detail(alert_id: api.Hash):
    with store.snapshot() as db:
        alert = db.execute(
            f"SELECT * FROM ({store.ALERTS}) a WHERE alert_id=%s", (alert_id,)
        ).fetchone()
        if alert is None:
            raise HTTPException(404, "Alert was not found")
        event_id, revision, version = (
            alert[k] for k in ("event_id", "revision", "model_version")
        )
        prediction = db.execute(
            f"SELECT * FROM ({store.PREDICTIONS}) p WHERE (event_id,revision,model_version)=(%s,%s,%s)",
            (event_id, revision, version),
        ).fetchone()
        return {
            "alert": alert,
            "transaction": store.transaction(db, event_id, revision),
            "prediction": prediction,
            "proof": store.proof(db, alert_id),
        }


@app.get("/proofs", response_model=api.Page[api.Proof])
def proofs(
    limit: Limit = 50,
    offset: Offset = 0,
    status: api.ProofStatus | None = None,
    scope: CanonicalFilter = "all",
):
    clauses, params = canonical_clauses(scope), []
    if status is not None:
        clauses.append("status=%s")
        params.append(status)
    with store.snapshot() as db:
        return store.page(
            db,
            store.PROOFS,
            clauses,
            params,
            "requested_at DESC,alert_id",
            limit,
            offset,
        )


@app.get("/proofs/{alert_id}", response_model=api.Proof)
def proof_detail(alert_id: api.Hash):
    with store.snapshot() as db:
        proof = store.proof(db, alert_id)
        if proof is None:
            raise HTTPException(404, "Audit record was not found")
        return proof


def verification(alert_id, content):
    try:
        with store.snapshot() as db:
            proof = store.proof(db, alert_id)
        chain = local_chain()
        manifest, contracts = load_deployment(chain, identifier(settings()))
        queued = bool(
            proof
            and proof["canonical"]
            and proof["retryable"]
            and proof["status"] in {"PENDING", "SUBMITTED", "FAILED"}
        )
        return verify_evidence_bytes(
            content,
            chain,
            contracts["AuditRegistry"],
            manifest["contracts"]["AuditRegistry"]["block_number"],
            alert_id=alert_id,
            confirmations=int(os.environ.get("AUDIT_CONFIRMATIONS", "0")),
            queued=queued,
        )
    except (
        OSError,
        RequestException,
        Web3Exception,
        psycopg.Error,
        RuntimeError,
        ValueError,
    ) as error:
        return {
            "status": "UNAVAILABLE",
            "alert_id": alert_id,
            "file_digest": digest_hex(content),
            "reason": type(error).__name__,
        }


@app.post(
    "/proofs/{alert_id}/verify",
    response_model=api.Verification,
    responses={
        413: {"model": api.ErrorMessage},
        415: {"model": api.ErrorMessage},
        503: {"model": api.Verification},
    },
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {"schema": {"type": "string", "format": "binary"}},
                "application/octet-stream": {
                    "schema": {"type": "string", "format": "binary"}
                },
            },
        }
    },
)
async def verify(alert_id: api.Hash, request: Request, response: Response):
    if request.headers.get("content-type", "").partition(";")[
        0
    ].strip().lower() not in {
        "application/json",
        "application/octet-stream",
    }:
        raise HTTPException(
            415, "Send the exact evidence bytes as JSON or octet-stream"
        )
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > MAX_EVIDENCE:
            raise HTTPException(413, "Evidence exceeds 64 KiB")
        content.extend(chunk)
    if not content:
        raise HTTPException(422, "Evidence is empty")
    result = await run_in_threadpool(verification, alert_id, bytes(content))
    if result["status"] == "UNAVAILABLE":
        response.status_code = 503
    return result


@app.post(
    "/simulations",
    status_code=202,
    response_model=api.Simulation,
    responses={409: {"model": api.ErrorMessage}},
)
def launch_simulation(data: api.LaunchSimulation, response: Response):
    with database() as db:
        try:
            run = simulations.launch(db, data.scenario)
        except simulations.Busy as error:
            raise HTTPException(
                409, "A simulation is already queued or running"
            ) from error
        except simulations.RunnerUnavailable as error:
            raise HTTPException(503, "Simulation runner is unavailable") from error
    response.headers["Location"] = f"/simulations/{run['run_id']}"
    return run


@app.get("/simulations", response_model=api.Page[api.Simulation])
def simulation_list(limit: Limit = 10, offset: Offset = 0):
    with store.snapshot() as db:
        result = store.page(
            db,
            "SELECT run_id,created_at FROM simulation_runs WHERE lab_request IS NULL",
            [],
            [],
            "created_at DESC,run_id DESC",
            limit,
            offset,
        )
        result["items"] = [
            store.simulation(db, item["run_id"]) for item in result["items"]
        ]
        return result


@app.get("/simulations/{run_id}", response_model=api.Simulation)
def simulation_detail(run_id: UUID):
    with store.snapshot() as db:
        run = store.simulation(db, run_id)
        if run is None:
            raise HTTPException(404, "Simulation was not found")
        return run
