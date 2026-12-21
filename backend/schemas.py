"""Versioned REST response and request types."""

from datetime import datetime
from typing import Annotated, Generic, Literal, TypeVar
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, StringConstraints

Hash = Annotated[str, StringConstraints(pattern=r"^0x[0-9a-f]{64}$")]
Address = Annotated[str, StringConstraints(pattern=r"^0x[0-9a-fA-F]{40}$")]
EventID = Annotated[
    str,
    StringConstraints(pattern=r"^[1-9][0-9]{0,18}:0x[0-9a-f]{64}:(0|[1-9][0-9]{0,9})$"),
]
Raw = Annotated[str, StringConstraints(pattern=r"^(0|[1-9][0-9]{0,77})$")]
Operation = Literal["PAYMENT", "LOAN_ISSUED", "LOAN_REPAID"]
Severity = Literal["NORMAL", "ELEVATED", "CRITICAL"]
AlertSeverity = Literal["ELEVATED", "CRITICAL"]
ProofStatus = Literal["PENDING", "SUBMITTED", "CONFIRMED", "FAILED"]
Scenario = Literal["S1", "S2", "S3", "S4", "S5", "S6"]
FeatureValue = float | int | bool | None
T = TypeVar("T")


class Versioned(BaseModel):
    schema_version: Literal[1] = 1


class Page(Versioned, Generic[T]):
    items: list[T]
    total: int
    limit: int
    offset: int


class Prediction(Versioned):
    event_id: EventID
    revision: int
    model_version: str
    features: dict[str, FeatureValue]
    risk_score: float
    severity: Severity
    elevated_threshold: float
    critical_threshold: float
    scored_at: AwareDatetime
    upstream_enriched_at: AwareDatetime
    scoring_ms: float
    retracted_at: AwareDatetime | None
    canonical: bool


class Transaction(Versioned):
    event_id: EventID
    chain_id: int
    tx_hash: Hash
    log_index: int
    block_number: int
    tx_index: int
    block_hash: Hash
    block_timestamp: AwareDatetime
    contract_address: Address
    actor: Address
    recipient: Address | None
    operation: Operation
    amount_raw: Raw
    loan_id: Raw | None
    remaining_debt_raw: Raw | None
    revision: int
    canonical: bool
    severity: Severity | None


class Orphan(Versioned):
    revision: int
    block_hash: Hash
    orphaned_at: AwareDatetime


class TransactionDetail(Versioned):
    transaction: Transaction
    features: dict[str, FeatureValue] | None
    context_missing: bool | None
    enriched_at: AwareDatetime | None
    predictions: list[Prediction]
    orphaned_revisions: list[Orphan]


class Alert(Versioned):
    alert_id: Hash
    event_id: EventID
    revision: int
    model_version: str
    severity: AlertSeverity
    raised_at: AwareDatetime
    retracted_at: AwareDatetime | None
    canonical: bool
    risk_score: float
    elevated_threshold: float
    critical_threshold: float
    operation: Operation
    amount_raw: Raw
    proof_status: ProofStatus | None


class Proof(Versioned):
    alert_id: Hash
    event_id: EventID
    revision: int
    chain_id: int
    canonical: bool
    original_tx_hash: Hash
    original_block: int
    original_log_index: int
    status: ProofStatus
    digest: Hash | None
    anchor_tx_hash: Hash | None
    anchor_block: int | None
    anchor_block_hash: Hash | None
    issuer: Address | None
    gas_used: int | None
    effective_gas_price: Raw | None
    gas_cost_wei: Raw | None
    requested_at: AwareDatetime
    submitted_at: AwareDatetime | None
    receipt_observed_at: AwareDatetime | None
    confirmed_at: AwareDatetime | None
    anchor_orphaned_at: AwareDatetime | None
    retryable: bool
    attempt_count: int


class AlertDetail(Versioned):
    alert: Alert
    transaction: Transaction
    prediction: Prediction
    proof: Proof | None


class Verification(Versioned):
    alert_id: Hash
    status: Literal["VERIFIED", "MISMATCH", "PENDING", "MISSING", "UNAVAILABLE"]
    file_digest: Hash
    registry_digest: Hash | None = None
    event_digest: Hash | None = None
    event_id: EventID | None = None
    issuer: Address | None = None
    anchor_tx_hash: Hash | None = None
    anchor_block: int | None = None
    additional_confirmations: int | None = None
    original_tx_hash: Hash | None = None
    original_block: int | None = None
    chain_id: int | None = None
    reason: str | None = None


class Network(Versioned):
    name: Literal["Local Anvil"] = "Local Anvil"
    chain_id: int
    contract_address: Address
    token_decimals: int


class Service(BaseModel):
    status: Literal["UP", "UNAVAILABLE", "STALE"]
    detail: str | None = None


class Health(Versioned):
    status: Literal["UP", "DEGRADED"]
    services: dict[str, Service]
    network: Network | None
    latest_block: int | None
    kafka_lag: dict[str, int | None]


class Bucket(BaseModel):
    hour: AwareDatetime
    operation: Operation
    count: int


class Checkpoint(BaseModel):
    scanned_block: int
    published_block: int
    revision: int


class Metrics(Versioned):
    network: Network
    transactions: int
    transaction_history: int
    predictions: int
    prediction_history: int
    alerts: int
    alert_history: int
    confirmed_proofs: int
    historical_confirmed_proofs: int
    operations: dict[Operation, int]
    severities: dict[Severity, int]
    activity: list[Bucket]
    checkpoint: Checkpoint | None
    outbox_pending: int
    rejected_messages: int
    audit_retries_pending: int


class LaunchSimulation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenario: Scenario


class SimulationResult(BaseModel):
    tx_hash: Hash
    event_id: EventID | None
    operation: Operation | None
    severity: Severity | None
    alert_id: Hash | None


class Simulation(Versioned):
    run_id: UUID
    scenario: Scenario
    seed: int
    count: int
    planned_transactions: int
    completed_transactions: int
    status: Literal["QUEUED", "RUNNING", "SUCCEEDED", "FAILED"]
    created_at: AwareDatetime
    started_at: AwareDatetime | None
    finished_at: AwareDatetime | None
    error: str | None
    results: list[SimulationResult]


class ErrorMessage(BaseModel):
    detail: str


def valid_period(start: datetime | None, end: datetime | None):
    return start is None or end is None or start < end
