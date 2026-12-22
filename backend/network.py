"""Read-only graph of canonical DeFi events, their scores, alerts and proofs.

Edges come from the three DeFiPlatform domain events that the collector stores. The
ERC-20 Transfer log emitted by the same call describes the same movement, so it is not
counted again. Audit anchors are never edges.
"""

import json
from decimal import Decimal, localcontext
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from pydantic import AwareDatetime, BaseModel, StringConstraints

from backend import store
from backend.lab_chain import accounts
from backend.lab_schemas import DecimalAmount
from backend.schemas import (
    Address,
    EventID,
    Hash,
    Operation,
    ProofStatus,
    Raw,
    Severity,
    Versioned,
    valid_period,
)
from ingestion.runtime import settings
from simulator.local_chain import deployment_path, identifier

router = APIRouter(tags=["Transaction network"])
MAX_EVENTS = 1000
MAX_RUNS = 50
PLATFORM = "DeFiPlatform"
WalletSearch = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9-]{1,42}$")]
HashPrefix = Annotated[
    str, StringConstraints(pattern=r"^0x[0-9a-fA-F]{1,64}$", to_lower=True)
]

RUNS = """
    SELECT l.tx_hash, r.run_id, r.lab_request->>'kind' AS run_kind, r.created_at AS run_at
    FROM lab_steps l JOIN simulation_runs r USING (run_id) WHERE l.tx_hash IS NOT NULL
    UNION ALL
    SELECT s.tx_hash, r.run_id, 'dashboard', r.created_at
    FROM simulation_transactions s JOIN simulation_runs r USING (run_id)
"""
# source and target follow the money. The caller of every operation is the actor.
EVENTS = f"""
    SELECT t.event_id, t.chain_id, t.tx_hash, t.log_index, t.block_number, t.tx_index,
           t.block_hash, t.block_timestamp, t.revision, t.operation, t.amount_raw,
           t.loan_id::text, t.actor,
           CASE t.operation WHEN 'LOAN_ISSUED' THEN t.contract_address ELSE t.actor END AS source,
           CASE t.operation WHEN 'PAYMENT' THEN t.recipient
                            WHEN 'LOAN_ISSUED' THEN t.actor
                            ELSE t.contract_address END AS target,
           p.risk_score, p.severity, p.model_version, p.scored_at,
           a.alert_id, ap.status AS proof_status, ap.anchor_tx_hash, ap.anchor_block,
           ap.confirmed_at, ap.anchor_orphaned_at, r.run_id, r.run_kind, r.run_at
    FROM transactions t
    JOIN stream_config c USING (chain_id, contract_address)
    LEFT JOIN LATERAL (
        SELECT p.* FROM predictions p JOIN prediction_events e USING (event_id, revision)
        WHERE (p.event_id,p.revision,e.block_hash) = (t.event_id,t.revision,t.block_hash)
          AND p.retracted_at IS NULL
        ORDER BY p.scored_at DESC, p.model_version DESC LIMIT 1
    ) p ON true
    LEFT JOIN alerts a ON (a.event_id,a.revision,a.model_version) =
                          (p.event_id,p.revision,p.model_version) AND a.retracted_at IS NULL
    LEFT JOIN audit_proofs ap USING (alert_id)
    LEFT JOIN (SELECT DISTINCT ON (tx_hash) * FROM ({RUNS}) x ORDER BY tx_hash, run_at) r
           ON r.tx_hash = t.tx_hash
"""
ENTITIES = f"""
    WITH flows AS (
        SELECT source AS address, target AS other, 'out' AS side, * FROM ({EVENTS}) e
        UNION ALL
        SELECT target, source, 'in', * FROM ({EVENTS}) e
    ), debts AS (
        SELECT l.borrower AS address, count(*) AS n, sum(l.remaining_debt) AS owed
        FROM loans l JOIN stream_config USING (chain_id, contract_address)
        WHERE l.remaining_debt > 0 GROUP BY 1
    )
    SELECT f.address,
           count(*) FILTER (WHERE side='in') AS incoming_count,
           count(*) FILTER (WHERE side='out') AS outgoing_count,
           coalesce(sum(amount_raw) FILTER (WHERE side='in'), 0)::text AS incoming_raw,
           coalesce(sum(amount_raw) FILTER (WHERE side='out'), 0)::text AS outgoing_raw,
           count(DISTINCT other) AS counterparties,
           count(*) FILTER (WHERE severity='ELEVATED') AS elevated_alerts,
           count(*) FILTER (WHERE severity='CRITICAL') AS critical_alerts,
           max(block_timestamp) AS latest_at,
           coalesce(max(d.n), 0) AS active_loans,
           coalesce(max(d.owed), 0)::text AS outstanding_raw
    FROM flows f LEFT JOIN debts d USING (address)
    WHERE f.address = ANY(%s) GROUP BY f.address ORDER BY f.address
"""


class NetworkEvent(BaseModel):
    event_id: EventID
    chain_id: int
    tx_hash: Hash
    log_index: int
    block_number: int
    block_hash: Hash
    block_timestamp: AwareDatetime
    revision: int
    canonical: Literal[True] = True
    operation: Operation
    actor: Address
    source: Address
    target: Address
    amount_raw: Raw
    loan_id: Raw | None
    prediction_status: Literal["SCORED", "PENDING"]
    risk_score: float | None
    severity: Severity | None
    model_version: str | None
    scored_at: AwareDatetime | None
    alert_id: Hash | None
    proof_status: ProofStatus | None
    anchor_tx_hash: Hash | None
    anchor_block: int | None
    confirmed_at: AwareDatetime | None
    anchor_orphaned_at: AwareDatetime | None
    run_id: UUID | None


class Lifetime(BaseModel):
    incoming_count: int
    outgoing_count: int
    incoming_raw: Raw
    outgoing_raw: Raw
    counterparties: int
    elevated_alerts: int
    critical_alerts: int
    latest_at: AwareDatetime
    active_loans: int
    outstanding_raw: Raw


class Entity(BaseModel):
    address: Address
    type: Literal["wallet", "contract"]
    label: str | None
    role: Literal["actor", "recipient", "lending_protocol"] | None
    lifetime: Lifetime | None


class NetworkRun(BaseModel):
    run_id: UUID
    kind: Literal["manual", "campaign", "dashboard"]
    created_at: AwareDatetime
    events: int


class NetworkSnapshot(Versioned):
    chain_id: int
    contract_address: Address
    token_decimals: int
    revision: int
    published_block: int | None
    latest_event_at: AwareDatetime | None
    window_start: AwareDatetime | None
    total_events: int
    matched_events: int
    truncated: bool
    labels_available: bool
    entities: list[Entity]
    events: list[NetworkEvent]
    runs: list[NetworkRun]


def labels():
    """Names of the configured test wallets. They are not verified identities."""
    try:
        manifest = json.loads(deployment_path(identifier(settings())).read_text())
        return {
            address.lower(): label for address, label in accounts(manifest).items()
        }
    except (OSError, RuntimeError, ValueError, KeyError):
        return None


def raw_units(amount, decimals):
    if amount is None:
        return None
    with localcontext() as context:
        context.prec = 400  # DecimalAmount allows at most 334 characters.
        return Decimal(amount).scaleb(decimals)


def check_ranges(start, end, min_amount, max_amount):
    if not valid_period(start, end):
        raise HTTPException(422, "start must be earlier than end")
    if (
        min_amount is not None
        and max_amount is not None
        and Decimal(min_amount) > Decimal(max_amount)
    ):
        raise HTTPException(422, "Minimum amount exceeds the maximum amount")


def names(config, known):
    return {address: label for address, (label, _) in (known or {}).items()} | {
        config["contract_address"]: PLATFORM
    }


def event_clauses(config, known, **filters):
    """Bound conditions shared by the graph and the Investigation Center."""
    wallet = filters["wallet"]
    prefix = named = None
    if wallet and wallet.lower().startswith("0x"):
        prefix = wallet.lower()
    elif wallet:
        named = [
            address
            for address, name in names(config, known).items()
            if wallet.lower() in name.lower()
        ]
    decimals = config["token_decimals"]
    clauses, params = [], []
    for clause, value in (
        ("block_timestamp >= %s", filters["start"]),
        ("block_timestamp < %s", filters["end"]),
        ("operation = ANY(%s)", filters["operation"]),
        ("coalesce(severity,'PENDING') = ANY(%s)", filters["severity"]),
        ("(starts_with(source,%s) OR starts_with(target,%s))", prefix),
        ("(source = ANY(%s) OR target = ANY(%s))", named),
        ("amount_raw >= %s", raw_units(filters["min_amount"], decimals)),
        ("amount_raw <= %s", raw_units(filters["max_amount"], decimals)),
        ("starts_with(tx_hash,%s)", filters["tx_hash"]),
        ("run_id = %s", filters["run_id"]),
    ):
        if value is not None:
            clauses.append(clause)
            params.extend([value] * clause.count("%s"))
    return clauses, params


@router.get("/network", response_model=NetworkSnapshot)
def network(
    limit: Annotated[int, Query(ge=1, le=MAX_EVENTS)] = 500,
    window_seconds: Annotated[
        int | None,
        Query(ge=60, le=366 * 86_400, description="Ends at the latest event time."),
    ] = None,
    start: AwareDatetime | None = None,
    end: AwareDatetime | None = None,
    operation: Annotated[list[Operation] | None, Query(max_length=3)] = None,
    severity: Annotated[
        list[Literal["NORMAL", "ELEVATED", "CRITICAL", "PENDING"]] | None,
        Query(max_length=4, description="PENDING selects events without a score."),
    ] = None,
    wallet: Annotated[
        WalletSearch | None,
        Query(description="An address, an address prefix, or part of a label."),
    ] = None,
    min_amount: Annotated[
        DecimalAmount | None, Query(description="Token units, compared exactly.")
    ] = None,
    max_amount: DecimalAmount | None = None,
    tx_hash: Annotated[HashPrefix | None, Query(description="Hash or prefix.")] = None,
    run_id: UUID | None = None,
):
    """Newest canonical events matching every filter, with the wallets they connect."""
    if window_seconds is not None and (start or end):
        raise HTTPException(422, "Use either window_seconds or start and end")
    check_ranges(start, end, min_amount, max_amount)

    with store.snapshot() as db:
        config = store.network(db)
        scope = (config["chain_id"], config["contract_address"])
        state = db.execute(
            """
            SELECT count(*) AS total, max(block_timestamp) AS latest,
                   max(block_timestamp) - make_interval(secs => %s) AS window_start
            FROM transactions WHERE (chain_id,contract_address)=(%s,%s)
            """,
            (window_seconds, *scope),
        ).fetchone()
        checkpoint = db.execute(
            """
            SELECT revision,published_block FROM checkpoints
            WHERE (chain_id,contract_address)=(%s,%s)
            """,
            scope,
        ).fetchone()
        known = labels()
        clauses, params = event_clauses(
            config,
            known,
            start=state["window_start"] or start,
            end=end,
            operation=operation,
            severity=severity,
            wallet=wallet,
            min_amount=min_amount,
            max_amount=max_amount,
            tx_hash=tx_hash,
            run_id=run_id,
        )
        rows = db.execute(
            f"""
            SELECT *, count(*) OVER () AS matched FROM ({EVENTS}) e
            WHERE {" AND ".join(clauses) or "true"}
            ORDER BY block_number DESC, tx_index DESC, log_index DESC LIMIT %s
            """,
            (*params, limit),
        ).fetchall()
        addresses = {row[side] for row in rows for side in ("source", "target")} | set(
            known or ()
        )
        lifetimes = {
            row.pop("address"): row
            for row in db.execute(ENTITIES, (sorted(addresses),)).fetchall()
        }
        runs = db.execute(
            f"""
            SELECT run_id, run_kind AS kind, run_at AS created_at, count(*) AS events
            FROM ({EVENTS}) e WHERE run_id IS NOT NULL
            GROUP BY 1,2,3 ORDER BY 3 DESC, 1 LIMIT {MAX_RUNS}
            """
        ).fetchall()

    def entity(address):
        if address == config["contract_address"]:
            kind, label, role = "contract", PLATFORM, "lending_protocol"
        else:
            kind = "wallet"
            label, role = (known or {}).get(address, (None, None))
        return {
            "address": address,
            "type": kind,
            "label": label,
            "role": role,
            "lifetime": lifetimes.get(address),
        }

    matched = rows[0]["matched"] if rows else 0
    return config | {
        "revision": checkpoint["revision"] if checkpoint else 0,
        "published_block": checkpoint["published_block"] if checkpoint else None,
        "latest_event_at": state["latest"],
        "window_start": state["window_start"],
        "total_events": state["total"],
        "matched_events": matched,
        "truncated": matched > len(rows),
        "labels_available": known is not None,
        "entities": [entity(address) for address in sorted(addresses)],
        "events": [
            row
            | {
                "amount_raw": str(row["amount_raw"]),
                "prediction_status": "SCORED" if row["severity"] else "PENDING",
            }
            for row in rows
        ],
        "runs": runs,
    }
