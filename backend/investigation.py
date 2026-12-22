"""Read-only investigation of recorded events, their model inputs, alerts and proofs."""

import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from pydantic import AwareDatetime, BaseModel
from web3 import Web3
from web3.logs import DISCARD

from audit.registry import proof_entry, receipt_for
from backend import lab_store, store
from backend.lab_api import CHAIN_ERRORS
from backend.lab_chain import lab_chain
from backend.lab_schemas import DecimalAmount
from backend.network import (
    RUNS,
    HashPrefix,
    WalletSearch,
    check_ranges,
    event_clauses,
    labels,
    names,
)
from backend.schemas import (
    Address,
    EventID,
    FeatureValue,
    Hash,
    Operation,
    Page,
    Prediction,
    Proof,
    Raw,
    Severity,
    Transaction,
    Versioned,
)

router = APIRouter(prefix="/investigation", tags=["Investigation Center"])
METADATA = Path("/workspace/model/metadata.json")
HISTORY_ITEMS = 25
AuditStatus = Literal[
    "NONE", "PENDING", "SUBMITTED", "CONFIRMED", "FAILED", "ANCHOR_ORPHANED"
]

# One row per stored revision. A score belongs to one revision and block hash, so a
# replacement never shows the score, alert or proof of the event it replaced.
RECORDS = f"""
    SELECT v.event_id, v.revision, v.canonical, v.chain_id, v.tx_hash, v.log_index,
           v.block_number, v.tx_index, v.block_hash, v.block_timestamp, v.contract_address,
           v.operation, v.actor, v.amount_raw::numeric AS amount_raw, v.loan_id,
           CASE v.operation WHEN 'LOAN_ISSUED' THEN v.contract_address ELSE v.actor END AS source,
           CASE v.operation WHEN 'PAYMENT' THEN v.recipient
                            WHEN 'LOAN_ISSUED' THEN v.actor
                            ELSE v.contract_address END AS target,
           p.risk_score, p.severity, p.model_version, p.scored_at,
           a.alert_id, a.raised_at, a.retracted_at,
           CASE WHEN ap.alert_id IS NULL THEN 'NONE'
                WHEN ap.anchor_orphaned_at IS NOT NULL THEN 'ANCHOR_ORPHANED'
                ELSE ap.status END AS audit_status,
           r.run_id, r.run_kind
    FROM ({store.TX_VERSIONS}) v
    JOIN stream_config c USING (chain_id, contract_address)
    LEFT JOIN LATERAL (
        SELECT p.* FROM predictions p JOIN prediction_events e USING (event_id, revision)
        WHERE (p.event_id,p.revision,e.block_hash) = (v.event_id,v.revision,v.block_hash)
          AND (p.retracted_at IS NULL OR NOT v.canonical)
        ORDER BY p.scored_at DESC, p.model_version DESC LIMIT 1
    ) p ON true
    LEFT JOIN alerts a ON (a.event_id,a.revision,a.model_version) =
                          (p.event_id,p.revision,p.model_version)
    LEFT JOIN audit_proofs ap USING (alert_id)
    LEFT JOIN (SELECT DISTINCT ON (tx_hash) * FROM ({RUNS}) x ORDER BY tx_hash, run_at) r
           ON r.tx_hash = v.tx_hash
"""
SORTS = {
    "time": "block_number {0}, tx_index {0}, log_index {0}",
    "amount": "amount_raw {0}",
    "score": "risk_score {0} NULLS LAST",
    "operation": "operation {0}",
    "detected": "raised_at {0} NULLS LAST",
}
# Recorded pipeline times of one revision. After a reorganization the canonical rows are
# gone, but the outbox, the prediction and the alert still hold what was observed.
OBSERVED = """
    SELECT coalesce(l.state,'MINED') AS state, l.submitted_at, l.receipt_at,
           (SELECT created_at FROM outbox WHERE payload->>'kind'='event'
              AND payload->>'tx_hash'=v.tx_hash AND payload->>'block_hash'=v.block_hash
              AND payload->>'log_index'=v.log_index::text ORDER BY seq LIMIT 1) AS collected_at,
           t.received_at AS ingested_at, s.received_at AS session_at,
           s.session_id, s.device_id, s.submitted_at AS session_submitted_at,
           coalesce(e.context_missing,(o.payload->>'context_missing')::boolean) AS context_missing,
           coalesce(e.enriched_at,o.created_at) AS enriched_at,
           coalesce(e.features,o.payload->'features') AS features
    FROM (VALUES (%(event_id)s::text,%(revision)s::bigint,%(block_hash)s::text,
                  %(chain_id)s::bigint,%(tx_hash)s::text,%(log_index)s::int))
         v(event_id,revision,block_hash,chain_id,tx_hash,log_index)
    LEFT JOIN transactions t ON (t.event_id,t.revision,t.block_hash) =
                                (v.event_id,v.revision,v.block_hash)
    LEFT JOIN enriched_transactions e ON e.event_id=t.event_id
    LEFT JOIN outbox o ON o.message_id=concat('enriched:',v.event_id,':',v.revision)
    LEFT JOIN sessions s ON (s.chain_id,s.tx_hash)=(v.chain_id,v.tx_hash)
    LEFT JOIN lab_steps l ON (l.tx_hash,l.block_hash)=(v.tx_hash,v.block_hash)
"""
# Only events strictly before the selected position, as in the feature computation.
PRIOR = """
    WITH prior AS (
        SELECT *, (actor=%(actor)s) AS own,
               CASE operation WHEN 'LOAN_ISSUED' THEN contract_address ELSE actor END AS source,
               CASE operation WHEN 'PAYMENT' THEN recipient WHEN 'LOAN_ISSUED' THEN actor
                              ELSE contract_address END AS target
        FROM transactions
        WHERE (chain_id,contract_address)=(%(chain_id)s,%(contract_address)s)
          AND (actor=%(actor)s OR recipient=%(actor)s)
          AND (block_number,tx_index,log_index) <
              (%(block_number)s,%(tx_index)s,%(log_index)s)
          AND block_timestamp <= %(block_timestamp)s
    )
"""


class Record(BaseModel):
    event_id: EventID
    revision: int
    canonical: bool
    tx_hash: Hash
    block_number: int
    block_timestamp: AwareDatetime
    operation: Operation
    source: Address
    target: Address
    amount_raw: Raw
    risk_score: float | None
    severity: Severity | None
    model_version: str | None
    scored_at: AwareDatetime | None
    alert_id: Hash | None
    raised_at: AwareDatetime | None
    retracted_at: AwareDatetime | None
    audit_status: AuditStatus
    run_id: UUID | None


class Records(Page[Record]):
    token_decimals: int
    contract_address: Address
    labels: dict[Address, str]
    labels_available: bool


class Observed(BaseModel):
    state: Literal[
        "PENDING", "COMPLETE", "FAILED", "INCOMPLETE", "NOT_APPLICABLE", "NOT_RECORDED"
    ]
    at: AwareDatetime | None = None


class Run(BaseModel):
    run_id: UUID
    kind: Literal["manual", "campaign", "dashboard"]


class Context(BaseModel):
    missing: bool | None
    session_id: str | None
    device_id: str | None
    submitted_at: AwareDatetime | None
    received_at: AwareDatetime | None


class Calibration(BaseModel):
    validation_events: int
    elevated_above: float
    critical_above: float
    lower_scoring_events: int | None


class Revision(BaseModel):
    revision: int
    canonical: bool
    block_hash: Hash
    orphaned_at: AwareDatetime | None
    viewable: bool


class OperationHistory(BaseModel):
    operation: Operation
    count: int
    total_raw: Raw
    min_raw: Raw
    max_raw: Raw
    latest_at: AwareDatetime


class Flow(BaseModel):
    count: int
    total_raw: Raw


class Counterparty(BaseModel):
    address: Address
    sent: int
    received: int
    latest_at: AwareDatetime


class PriorEvent(BaseModel):
    event_id: EventID
    operation: Operation
    source: Address
    target: Address
    amount_raw: Raw
    block_number: int
    block_timestamp: AwareDatetime


class PriorLoan(BaseModel):
    loan_id: Raw
    principal_raw: Raw
    outstanding_raw: Raw
    issued_at: AwareDatetime
    repayments: int


class History(BaseModel):
    """What was recorded about the acting wallet before this event."""

    wallet: Address
    operations: list[OperationHistory]
    incoming: Flow
    outgoing: Flow
    counterparty_count: int
    counterparties: list[Counterparty]
    prior_payments_to_recipient: int | None
    active_loans: int
    loans_issued: int
    loans: list[PriorLoan]
    same_operation: list[PriorEvent]
    recent: list[PriorEvent]
    total: int


class Investigation(Versioned):
    transaction: Transaction
    source: Address
    target: Address
    labels: dict[Address, str]
    token_decimals: int
    run: Run | None
    revisions: list[Revision]
    prediction: Prediction | None
    calibration: Calibration | None
    features: dict[str, FeatureValue] | None
    context: Context
    stages: dict[str, Observed]
    alert_id: Hash | None
    alert_raised_at: AwareDatetime | None
    proof: Proof | None
    history: History | None


class Argument(BaseModel):
    name: str
    value: str


class DecodedEvent(BaseModel):
    name: str
    contract: str
    address: Address
    log_index: int
    selected: bool
    arguments: list[Argument]


class Receipt(BaseModel):
    status: Literal["SUCCESS", "REVERTED"]
    block_number: int
    block_hash: Hash
    matches_record: bool
    confirmations: int
    gas_used: int
    effective_gas_price: Raw
    gas_cost_wei: Raw
    sender: Address
    contract_address: Address | None
    contract_name: str | None
    events: list[DecodedEvent]


class RegistryEntry(BaseModel):
    digest: Hash
    issuer: Address
    matches_record: bool


class Execution(Versioned):
    latest_block: int
    receipt: Receipt | None
    registry: RegistryEntry | None


@lru_cache(maxsize=1)
def model_metadata():
    return json.loads(METADATA.read_text())


def calibration(prediction, operation):
    """Facts about the frozen score scale, only for the exact model that scored."""
    try:
        metadata = model_metadata()
        if metadata["model_version"] != prediction["model_version"]:
            return None
        cutoffs = metadata["raw_cutoffs_exclusive"][metadata["selected_model"]]
        values = cutoffs[operation]
        # The score is 100 * k / n, so k is recoverable. Do not guess if it is not whole.
        lower = prediction["risk_score"] * values["validation_normals"] / 100
        return {
            "validation_events": values["validation_normals"],
            "elevated_above": values["elevated"],
            "critical_above": values["critical"],
            "lower_scoring_events": round(lower)
            if abs(lower - round(lower)) < 1e-6
            else None,
        }
    except (OSError, ValueError, KeyError):
        return None


def prior_history(db, event):
    """Fixed number of bounded queries over the canonical prefix of the wallet."""
    params = {
        key: event[key]
        for key in (
            "actor",
            "chain_id",
            "contract_address",
            "block_number",
            "tx_index",
            "log_index",
            "block_timestamp",
            "operation",
            "recipient",
        )
    }

    def rows(query):
        return db.execute(PRIOR + query, params).fetchall()

    fields = "event_id,operation,source,target,amount_raw::text,block_number,block_timestamp"
    newest = f"ORDER BY block_number DESC,tx_index DESC,log_index DESC LIMIT {HISTORY_ITEMS}"
    totals = rows("""
        SELECT count(*) AS total, count(DISTINCT CASE WHEN source=%(actor)s THEN target
                                                      ELSE source END) AS counterparty_count,
               count(*) FILTER (WHERE target=%(actor)s) AS incoming,
               coalesce(sum(amount_raw) FILTER (WHERE target=%(actor)s),0)::text AS incoming_raw,
               count(*) FILTER (WHERE source=%(actor)s) AS outgoing,
               coalesce(sum(amount_raw) FILTER (WHERE source=%(actor)s),0)::text AS outgoing_raw,
               count(*) FILTER (WHERE own AND operation='PAYMENT'
                                AND recipient=%(recipient)s::text) AS to_recipient
        FROM prior
    """)[0]
    loans = rows("""
        , issued AS (SELECT * FROM prior WHERE own AND operation='LOAN_ISSUED'),
        repaid AS (
            SELECT loan_id, count(*) AS n, min(remaining_debt_raw) AS debt
            FROM prior WHERE own AND operation='LOAN_REPAID' GROUP BY loan_id
        ), state AS (
            SELECT i.loan_id::text, i.amount_raw::text AS principal_raw,
                   coalesce(r.debt,i.amount_raw) AS debt, i.block_timestamp AS issued_at,
                   coalesce(r.n,0) AS repayments, i.block_number
            FROM issued i LEFT JOIN repaid r USING (loan_id)
        )
        SELECT loan_id,principal_raw,debt::text AS outstanding_raw,issued_at,repayments,
               count(*) FILTER (WHERE debt>0) OVER () AS active, count(*) OVER () AS issued
        FROM state ORDER BY (debt>0) DESC, block_number DESC LIMIT 25
    """)
    return {
        "wallet": event["actor"],
        "operations": rows("""
            SELECT operation,count(*) AS count,sum(amount_raw)::text AS total_raw,
                   min(amount_raw)::text AS min_raw,max(amount_raw)::text AS max_raw,
                   max(block_timestamp) AS latest_at
            FROM prior WHERE own GROUP BY operation ORDER BY operation
        """),
        "incoming": {"count": totals["incoming"], "total_raw": totals["incoming_raw"]},
        "outgoing": {"count": totals["outgoing"], "total_raw": totals["outgoing_raw"]},
        "counterparty_count": totals["counterparty_count"],
        "counterparties": rows("""
            SELECT CASE WHEN source=%(actor)s THEN target ELSE source END AS address,
                   count(*) FILTER (WHERE source=%(actor)s) AS sent,
                   count(*) FILTER (WHERE target=%(actor)s) AS received,
                   max(block_timestamp) AS latest_at
            FROM prior GROUP BY 1 ORDER BY count(*) DESC,1 LIMIT 10
        """),
        "prior_payments_to_recipient": totals["to_recipient"]
        if event["recipient"]
        else None,
        "active_loans": loans[0]["active"] if loans else 0,
        "loans_issued": loans[0]["issued"] if loans else 0,
        "loans": loans,
        "same_operation": rows(
            f"SELECT {fields} FROM prior WHERE own AND operation=%(operation)s {newest}"
        ),
        "recent": rows(f"SELECT {fields} FROM prior {newest}"),
        "total": totals["total"],
    }


def lifecycle(observed, record, proof):
    """Reuse the Lab rules, then mark observations that were never recorded."""
    canonical = record["canonical"]
    stages = lab_store.step(
        observed
        | {
            "canonical": canonical,
            # Correlation finished at the later of two arrivals. A reorganization removes
            # the arrival time of the event, so that moment is then unknown.
            "session_at": observed["ingested_at"] and observed["session_at"],
            "severity": record["severity"],
            "alert_severity": None,
            "scored_at": record["scored_at"],
            "raised_at": record["raised_at"],
            "alert_id": record["alert_id"],
            "proof_status": proof and proof["status"],
            "retryable": proof and proof["retryable"],
            "confirmed_at": proof and proof["confirmed_at"],
            "anchor_orphaned_at": proof and proof["anchor_orphaned_at"],
        }
        | dict.fromkeys(
            (
                "model_version",
                "risk_score",
                "elevated_threshold",
                "critical_threshold",
                "anchor_tx_hash",
                "anchor_block",
                "proof_submitted_at",
            )
        )
    )["stages"]
    # The event exists in a block, so it was submitted and mined. Without a Lab record
    # nobody observed when.
    if observed["submitted_at"] is None:
        stages["submitted"] = {"state": "NOT_RECORDED"}
    if observed["receipt_at"] is None:
        stages["mined"] = {"state": "COMPLETE"}
    if observed["ingested_at"] is None and observed["context_missing"] is False:
        stages["correlated"] = {"state": "COMPLETE"}
    if not canonical:
        for value in stages.values():
            if value["state"] == "INCOMPLETE" and value["at"] is None:
                value["state"] = "NOT_RECORDED"
    return stages


@router.get("/events", response_model=Records)
def events(
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
    sort: Literal["time", "amount", "score", "operation", "detected"] = "time",
    direction: Literal["asc", "desc"] = "desc",
    alerts_only: bool = False,
    scope: Literal["canonical", "historical", "all"] = "canonical",
    start: AwareDatetime | None = None,
    end: AwareDatetime | None = None,
    operation: Annotated[list[Operation] | None, Query(max_length=3)] = None,
    severity: Annotated[
        list[Literal["NORMAL", "ELEVATED", "CRITICAL", "PENDING"]] | None,
        Query(max_length=4, description="PENDING selects events without a score."),
    ] = None,
    audit_status: Annotated[list[AuditStatus] | None, Query(max_length=6)] = None,
    wallet: Annotated[
        WalletSearch | None,
        Query(description="An address, an address prefix, or part of a label."),
    ] = None,
    min_amount: Annotated[
        DecimalAmount | None, Query(description="Token units, compared exactly.")
    ] = None,
    max_amount: DecimalAmount | None = None,
    min_score: Annotated[float | None, Query(ge=0, le=100)] = None,
    max_score: Annotated[float | None, Query(ge=0, le=100)] = None,
    tx_hash: Annotated[HashPrefix | None, Query(description="Hash or prefix.")] = None,
    alert_id: Hash | None = None,
    run_id: UUID | None = None,
):
    """Stored event revisions with their own score, alert and audit status."""
    check_ranges(start, end, min_amount, max_amount)
    if min_score is not None and max_score is not None and min_score > max_score:
        raise HTTPException(422, "Minimum score exceeds the maximum score")
    with store.snapshot() as db:
        config, known = store.network(db), labels()
        clauses, params = event_clauses(
            config,
            known,
            start=start,
            end=end,
            operation=operation,
            severity=severity,
            wallet=wallet,
            min_amount=min_amount,
            max_amount=max_amount,
            tx_hash=tx_hash,
            run_id=run_id,
        )
        if scope != "all":
            clauses.append("canonical" if scope == "canonical" else "NOT canonical")
        if alerts_only:
            clauses.append("alert_id IS NOT NULL")
        for clause, value in (
            ("audit_status = ANY(%s)", audit_status),
            ("risk_score >= %s", min_score),
            ("risk_score <= %s", max_score),
            ("alert_id = %s", alert_id),
        ):
            if value is not None:
                clauses.append(clause)
                params.append(value)
        newest = SORTS["time"].format("desc")
        result = store.page(
            db,
            RECORDS,
            clauses,
            params,
            f"{SORTS[sort].format(direction)}, {newest}, event_id, revision DESC",
            limit,
            offset,
        )
    for item in result["items"]:
        item["amount_raw"] = str(item["amount_raw"])
    return result | {
        "token_decimals": config["token_decimals"],
        "contract_address": config["contract_address"],
        "labels": names(config, known),
        "labels_available": known is not None,
    }


def find_record(db, event_id, revision):
    record = db.execute(
        f"""
        SELECT * FROM ({RECORDS}) r WHERE event_id=%s AND (%s::bigint IS NULL OR revision=%s)
        ORDER BY canonical DESC, revision DESC LIMIT 1
        """,
        (event_id, revision, revision),
    ).fetchone()
    if record is None:
        raise HTTPException(404, "This event revision was not found")
    return record


RevisionFilter = Annotated[
    int | None,
    Query(ge=0, lt=2**63, description="Defaults to the canonical revision."),
]


@router.get("/events/{event_id}", response_model=Investigation)
def event_detail(event_id: EventID, revision: RevisionFilter = None):
    """Everything recorded about one event revision, without contacting the chain."""
    with store.snapshot() as db:
        config, known = store.network(db), labels()
        record = find_record(db, event_id, revision)
        event = store.transaction(db, event_id, record["revision"])
        observed = db.execute(OBSERVED, record).fetchone()
        prediction = None
        if record["model_version"]:
            prediction = db.execute(
                f"""
                SELECT * FROM ({store.PREDICTIONS}) p
                WHERE (event_id,revision,model_version)=(%s,%s,%s)
                """,
                (event_id, record["revision"], record["model_version"]),
            ).fetchone()
        proof = store.proof(db, record["alert_id"]) if record["alert_id"] else None
        revisions = db.execute(
            f"""
            SELECT revision, bool_or(canonical) AS canonical, min(block_hash) AS block_hash,
                   max(orphaned_at) AS orphaned_at, bool_or(viewable) AS viewable
            FROM (
                SELECT revision,canonical,block_hash,NULL::timestamptz AS orphaned_at,
                       true AS viewable FROM ({store.TX_VERSIONS}) v WHERE event_id=%(id)s
                UNION ALL
                SELECT revision,false,block_hash,orphaned_at,false
                FROM orphaned_transactions WHERE event_id=%(id)s
            ) r GROUP BY revision ORDER BY revision DESC
            """,
            {"id": event_id},
        ).fetchall()
        # Later reorganizations can change the prefix, so only the canonical revision has
        # a history that still matches what the features saw.
        history = prior_history(db, event) if record["canonical"] else None
    return {
        "transaction": event | {"severity": record["severity"]},
        "source": record["source"],
        "target": record["target"],
        "labels": names(config, known),
        "token_decimals": config["token_decimals"],
        "run": {"run_id": record["run_id"], "kind": record["run_kind"]}
        if record["run_id"]
        else None,
        "revisions": revisions,
        "prediction": prediction,
        "calibration": calibration(prediction, record["operation"])
        if prediction
        else None,
        # The prediction stores the exact input it was scored on.
        "features": prediction["features"] if prediction else observed["features"],
        "context": {
            "missing": observed["context_missing"],
            "session_id": observed["session_id"],
            "device_id": observed["device_id"],
            "submitted_at": observed["session_submitted_at"],
            "received_at": observed["session_at"],
        },
        "stages": lifecycle(observed, record, proof),
        "alert_id": record["alert_id"],
        "alert_raised_at": record["raised_at"],
        "proof": proof,
        "history": history,
    }


def decoded_events(contracts, receipt, log_index):
    decoded = []
    for contract_name, contract in contracts.items():
        for event in contract.events:
            for log in event().process_receipt(receipt, errors=DISCARD):
                if log.address != contract.address:
                    continue
                decoded.append(
                    {
                        "name": log.event,
                        "contract": contract_name,
                        "address": log.address.lower(),
                        "log_index": log.logIndex,
                        "selected": contract_name == "DeFiPlatform"
                        and log.logIndex == log_index,
                        "arguments": [
                            {
                                "name": name,
                                "value": Web3.to_hex(value)
                                if isinstance(value, bytes)
                                else str(value),
                            }
                            for name, value in log.args.items()
                        ],
                    }
                )
    return sorted(decoded, key=lambda item: item["log_index"])


@router.get(
    "/events/{event_id}/execution",
    response_model=Execution,
    description="Current receipt and registry entry, read from the local chain.",
)
def execution(event_id: EventID, revision: RevisionFilter = None):
    with store.snapshot() as db:
        record = find_record(db, event_id, revision)
        proof = store.proof(db, record["alert_id"]) if record["alert_id"] else None
    try:
        web3, _, contracts = lab_chain()
        latest = web3.eth.block_number
        found = receipt_for(web3, record["tx_hash"])
        registry = None
        if proof:
            entry = proof_entry(contracts["AuditRegistry"], record["alert_id"])
            if entry:
                _, digest, issuer = entry
                registry = {
                    "digest": Web3.to_hex(digest),
                    "issuer": issuer.lower(),
                    "matches_record": Web3.to_hex(digest) == proof["digest"],
                }
        receipt = None
        if found:
            block_hash = Web3.to_hex(found.blockHash)
            address = found.to.lower() if found.to else None
            receipt = {
                "status": "SUCCESS" if found.status == 1 else "REVERTED",
                "block_number": found.blockNumber,
                "block_hash": block_hash,
                "matches_record": block_hash == record["block_hash"],
                "confirmations": max(0, latest - found.blockNumber),
                "gas_used": found.gasUsed,
                "effective_gas_price": str(found.effectiveGasPrice),
                "gas_cost_wei": str(found.gasUsed * found.effectiveGasPrice),
                "sender": found["from"].lower(),
                "contract_address": address,
                "contract_name": next(
                    (
                        name
                        for name, contract in contracts.items()
                        if contract.address.lower() == address
                    ),
                    None,
                ),
                "events": decoded_events(contracts, found, record["log_index"]),
            }
    except CHAIN_ERRORS as error:
        raise HTTPException(503, "Local blockchain data is unavailable") from error
    return {"latest_block": latest, "receipt": receipt, "registry": registry}
