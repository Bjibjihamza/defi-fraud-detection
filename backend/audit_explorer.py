"""Read-only access to audit proofs, their stored evidence and the live registry.

Verification itself stays in POST /proofs/{alert_id}/verify, which uses audit.verifier.
"""

import json
import os
import stat
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import AwareDatetime, BaseModel
from web3 import Web3

from audit.proof_generator import EVIDENCE_ROOT, event_identity
from audit.registry import proof_entry, receipt_for
from backend import store
from backend.lab_api import CHAIN_ERRORS
from backend.lab_chain import lab_chain
from backend.network import HashPrefix, labels, names
from backend.schemas import (
    Address,
    AlertSeverity,
    ErrorMessage,
    EventID,
    Hash,
    Operation,
    Page,
    Raw,
    Transaction,
    Versioned,
    valid_period,
)
from ingestion.runtime import settings
from simulator.local_chain import deployment_path, identifier

router = APIRouter(prefix="/audit", tags=["Blockchain Audit"])
MAX_EVIDENCE = 64 * 1024
SAMPLES = 500
AnchorState = Literal[
    "PENDING", "SUBMITTED", "CONFIRMED", "FAILED", "CONFLICT", "ANCHOR_ORPHANED"
]
# The worker stores a conflict as a FAILED proof with the name of the conflict.
RECORDS = f"""
    SELECT p.*, CASE WHEN p.anchor_orphaned_at IS NOT NULL THEN 'ANCHOR_ORPHANED'
                     WHEN p.status='FAILED' AND ap.last_error IN ('ProofConflict','EvidenceConflict')
                     THEN 'CONFLICT' ELSE p.status END AS state,
           ap.last_error, ap.evidence_at, a.raised_at, a.retracted_at, a.model_version,
           a.severity, a.risk_score, a.elevated_threshold, a.critical_threshold,
           a.operation, a.amount_raw
    FROM ({store.PROOFS}) p JOIN audit_proofs ap USING (alert_id)
    JOIN ({store.ALERTS}) a USING (alert_id)
"""
SORTS = {
    "requested": "requested_at {0}",
    "confirmed": "confirmed_at {0} NULLS LAST",
    "score": "risk_score {0}",
    "operation": "operation {0}",
    "block": "anchor_block {0} NULLS LAST",
    "gas": "gas_used {0} NULLS LAST",
}


class ProofRecord(BaseModel):
    alert_id: Hash
    event_id: EventID
    revision: int
    canonical: bool
    original_tx_hash: Hash
    operation: Operation
    amount_raw: Raw
    risk_score: float
    severity: AlertSeverity
    state: AnchorState
    retryable: bool
    digest: Hash | None
    anchor_tx_hash: Hash | None
    anchor_block: int | None
    gas_used: int | None
    requested_at: AwareDatetime
    confirmed_at: AwareDatetime | None


class ProofRecords(Page[ProofRecord]):
    token_decimals: int


class Statistics(BaseModel):
    count: int
    minimum: float | None
    median: float | None
    mean: float | None
    maximum: float | None


class Sample(BaseModel):
    alert_id: Hash
    confirmed_at: AwareDatetime
    gas_used: int
    alert_to_confirmation_ms: float
    submission_to_receipt_ms: float


class Summary(Versioned):
    chain_id: int
    registry_address: Address | None
    total: int
    states: dict[AnchorState, int]
    canonical: int
    historical: int
    mined_anchor_attempts: int
    total_gas: int
    gas_used: Statistics
    alert_to_confirmation_ms: Statistics
    submission_to_receipt_ms: Statistics
    submission_to_confirmation_ms: Statistics
    samples: list[Sample]


class Evidence(BaseModel):
    available: bool
    size: int | None
    file_name: str | None
    recorded_at: AwareDatetime | None


class ProofDetail(Versioned):
    proof: ProofRecord
    transaction: Transaction
    labels: dict[Address, str]
    token_decimals: int
    chain_id: int
    model_version: str
    elevated_threshold: float
    critical_threshold: float
    retracted_at: AwareDatetime | None
    hash_algorithm: Literal["SHA-256"] = "SHA-256"
    registry_address: Address | None
    required_confirmations: int
    issuer: Address | None
    anchor_block_hash: Hash | None
    effective_gas_price: Raw | None
    gas_cost_wei: Raw | None
    attempt_count: int
    last_error: str | None
    evidence: Evidence
    raised_at: AwareDatetime
    requested_at: AwareDatetime
    submitted_at: AwareDatetime | None
    receipt_observed_at: AwareDatetime | None
    confirmed_at: AwareDatetime | None
    anchor_orphaned_at: AwareDatetime | None


class RegistryProof(BaseModel):
    digest: Hash
    event_digest: Hash
    issuer: Address
    digest_matches_record: bool
    event_matches_record: bool


class AnchorReceipt(BaseModel):
    status: Literal["SUCCESS", "REVERTED"]
    block_number: int
    block_hash: Hash
    matches_record: bool
    additional_confirmations: int
    gas_used: int
    effective_gas_price: Raw
    gas_cost_wei: Raw
    sender: Address
    contract_address: Address | None


class LiveProof(Versioned):
    chain_id: int
    latest_block: int
    registry_address: Address
    registry: RegistryProof | None
    receipt: AnchorReceipt | None


def registry_address():
    try:
        manifest = json.loads(deployment_path(identifier(settings())).read_text())
        return manifest["contracts"]["AuditRegistry"]["address"].lower()
    except (OSError, RuntimeError, ValueError, KeyError):
        return None


def read_evidence(alert_id):
    """Bytes of <alert id>.json. The name comes from the validated ID, never from input."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    handle = os.open(EVIDENCE_ROOT / f"{alert_id[2:]}.json", flags)
    with os.fdopen(handle, "rb") as file:
        if not stat.S_ISREG(os.fstat(handle).st_mode):
            raise OSError("Evidence is not a regular file")
        content = file.read(MAX_EVIDENCE + 1)
    if len(content) > MAX_EVIDENCE:
        raise OSError("Evidence exceeds the size limit")
    return content


def find_proof(db, alert_id):
    row = db.execute(
        f"SELECT * FROM ({RECORDS}) r WHERE alert_id=%s", (alert_id,)
    ).fetchone()
    if row is None:
        raise HTTPException(404, "No audit proof exists for this alert")
    return row


@router.get("/summary", response_model=Summary)
def summary():
    """Stored processing results. Nothing here is a cryptographic verification."""

    def statistics(name, expression):
        return f"""jsonb_build_object('count',count(*),'minimum',min({expression}),
            'median',percentile_cont(0.5) WITHIN GROUP (ORDER BY {expression}),
            'mean',avg({expression}),'maximum',max({expression})) AS {name}"""

    def elapsed(first, last):
        return f"(extract(epoch FROM {last}-{first})*1000)::float8"

    receipt = elapsed("submitted_at", "receipt_observed_at")
    alert = elapsed("raised_at", "confirmed_at")
    confirmed = f"FROM ({RECORDS}) r WHERE state='CONFIRMED'"
    with store.snapshot() as db:
        config = store.network(db)
        groups = db.execute(
            f"SELECT state,canonical,count(*) AS n FROM ({RECORDS}) r GROUP BY 1,2"
        ).fetchall()
        attempts = db.execute(
            "SELECT count(*) AS n,coalesce(sum(gas_used),0)::bigint AS gas"
            " FROM audit_attempts WHERE receipt_status IS NOT NULL AND orphaned_at IS NULL"
        ).fetchone()
        measured = db.execute(
            f"""
            SELECT {statistics("gas_used", "gas_used::float8")},
                   {statistics("alert_to_confirmation_ms", alert)},
                   {statistics("submission_to_receipt_ms", receipt)},
                   {
                statistics(
                    "submission_to_confirmation_ms",
                    elapsed("submitted_at", "confirmed_at"),
                )
            }
            {confirmed}
            """
        ).fetchone()
        samples = db.execute(
            f"""
            SELECT alert_id,confirmed_at,gas_used,{alert} AS alert_to_confirmation_ms,
                   {receipt} AS submission_to_receipt_ms
            {confirmed} ORDER BY confirmed_at DESC,alert_id LIMIT {SAMPLES}
            """
        ).fetchall()
    states, canonical = {}, 0
    for row in groups:
        states[row["state"]] = states.get(row["state"], 0) + row["n"]
        canonical += row["n"] * row["canonical"]
    total = sum(states.values())
    return measured | {
        "chain_id": config["chain_id"],
        "registry_address": registry_address(),
        "total": total,
        "states": states,
        "canonical": canonical,
        "historical": total - canonical,
        "mined_anchor_attempts": attempts["n"],
        "total_gas": attempts["gas"],
        "samples": samples[::-1],
    }


@router.get("/proofs", response_model=ProofRecords)
def proofs(
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
    sort: Literal[
        "requested", "confirmed", "score", "operation", "block", "gas"
    ] = "requested",
    direction: Literal["asc", "desc"] = "desc",
    alert_id: Annotated[HashPrefix | None, Query(description="ID or prefix.")] = None,
    tx_hash: Annotated[
        HashPrefix | None, Query(description="Original transaction hash or prefix.")
    ] = None,
    anchor_tx_hash: HashPrefix | None = None,
    digest: HashPrefix | None = None,
    operation: Annotated[list[Operation] | None, Query(max_length=3)] = None,
    state: Annotated[list[AnchorState] | None, Query(max_length=6)] = None,
    start: Annotated[
        AwareDatetime | None, Query(description="Earliest confirmation time.")
    ] = None,
    end: AwareDatetime | None = None,
    scope: Literal["canonical", "historical", "all"] = "all",
):
    if not valid_period(start, end):
        raise HTTPException(422, "start must be earlier than end")
    clauses, params = [], []
    if scope != "all":
        clauses.append("canonical" if scope == "canonical" else "NOT canonical")
    for clause, value in (
        ("starts_with(alert_id,%s)", alert_id),
        ("starts_with(original_tx_hash,%s)", tx_hash),
        ("starts_with(anchor_tx_hash,%s)", anchor_tx_hash),
        ("starts_with(digest,%s)", digest),
        ("operation = ANY(%s)", operation),
        ("state = ANY(%s)", state),
        ("confirmed_at >= %s", start),
        ("confirmed_at < %s", end),
    ):
        if value is not None:
            clauses.append(clause)
            params.append(value)
    with store.snapshot() as db:
        config = store.network(db)
        result = store.page(
            db,
            RECORDS,
            clauses,
            params,
            f"{SORTS[sort].format(direction)}, requested_at DESC, alert_id",
            limit,
            offset,
        )
    return result | {"token_decimals": config["token_decimals"]}


@router.get("/proofs/{alert_id}", response_model=ProofDetail)
def proof_detail(alert_id: Hash):
    """The stored processing record of one proof, without contacting the chain."""
    with store.snapshot() as db:
        config, known = store.network(db), labels()
        row = find_proof(db, alert_id)
        event = store.transaction(db, row["event_id"], row["revision"])
    try:
        size = len(read_evidence(alert_id))
    except OSError:
        size = None
    issuer = row["issuer"] and row["issuer"].lower()
    return row | {
        "proof": row,
        "transaction": event,
        "labels": names(config, known),
        "token_decimals": config["token_decimals"],
        "registry_address": registry_address(),
        "required_confirmations": int(os.environ.get("AUDIT_CONFIRMATIONS", "0")),
        "issuer": issuer,
        "evidence": {
            "available": size is not None,
            "size": size,
            "file_name": f"{alert_id[2:]}.json" if size is not None else None,
            "recorded_at": row["evidence_at"],
        },
    }


@router.get(
    "/proofs/{alert_id}/evidence",
    response_class=Response,
    responses={
        200: {"content": {"application/octet-stream": {}}},
        404: {"model": ErrorMessage},
    },
)
def evidence(alert_id: Hash):
    """The exact stored bytes, never parsed or re-encoded."""
    with store.snapshot() as db:
        find_proof(db, alert_id)
    try:
        content = read_evidence(alert_id)
    except FileNotFoundError as error:
        raise HTTPException(404, "No evidence file is stored for this proof") from error
    except OSError as error:
        raise HTTPException(503, "The stored evidence cannot be read") from error
    return Response(
        content,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{alert_id[2:]}.json"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/proofs/{alert_id}/chain", response_model=LiveProof)
def live_proof(alert_id: Hash):
    """The registry entry and anchor receipt as the local chain reports them now."""
    with store.snapshot() as db:
        row = find_proof(db, alert_id)
    try:
        web3, manifest, contracts = lab_chain()
        registry = contracts["AuditRegistry"]
        entry = proof_entry(registry, alert_id)
        found = row["anchor_tx_hash"] and receipt_for(web3, row["anchor_tx_hash"])
        # Read the height last, so a confirmation count is never negative.
        latest = web3.eth.block_number
    except CHAIN_ERRORS as error:
        raise HTTPException(503, "Local blockchain data is unavailable") from error
    result = {
        "chain_id": manifest["chain_id"],
        "latest_block": latest,
        "registry_address": registry.address.lower(),
        "registry": None,
        "receipt": None,
    }
    if entry:
        event_digest, digest, issuer = entry
        result["registry"] = {
            "digest": Web3.to_hex(digest),
            "event_digest": Web3.to_hex(event_digest),
            "issuer": issuer.lower(),
            "digest_matches_record": Web3.to_hex(digest) == row["digest"],
            "event_matches_record": Web3.to_hex(event_digest)
            == event_identity(row["event_id"]),
        }
    if found:
        block_hash = Web3.to_hex(found.blockHash)
        result["receipt"] = {
            "status": "SUCCESS" if found.status == 1 else "REVERTED",
            "block_number": found.blockNumber,
            "block_hash": block_hash,
            "matches_record": (found.blockNumber, block_hash)
            == (row["anchor_block"], row["anchor_block_hash"]),
            "additional_confirmations": latest - found.blockNumber,
            "gas_used": found.gasUsed,
            "effective_gas_price": str(found.effectiveGasPrice),
            "gas_cost_wei": str(found.gasUsed * found.effectiveGasPrice),
            "sender": found["from"].lower(),
            "contract_address": found.to.lower() if found.to else None,
        }
    return result
