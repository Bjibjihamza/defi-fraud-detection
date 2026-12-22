"""Public request and response contracts of the local transaction lab."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from backend.schemas import (
    Address,
    AlertSeverity,
    EventID,
    Hash,
    Operation,
    ProofStatus,
    Raw,
    Scenario,
    Severity,
    Transaction,
    Versioned,
)

DecimalAmount = Annotated[
    str,
    StringConstraints(
        pattern=r"^(0|[1-9][0-9]{0,77})(\.[0-9]{1,255})?$", max_length=334
    ),
]


class Manual(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["manual"]
    operation: Operation
    actor: Address
    recipient: Address | None = None
    amount: DecimalAmount
    loan_id: Raw | None = None

    @model_validator(mode="after")
    def shape(self):
        self.actor = self.actor.lower()
        if self.recipient is not None:
            self.recipient = self.recipient.lower()
        if self.operation == "PAYMENT":
            if (
                not self.recipient
                or self.actor == self.recipient
                or self.loan_id is not None
            ):
                raise ValueError("Select a different recipient for a payment")
        elif self.recipient is not None or (self.operation == "LOAN_REPAID") != bool(
            self.loan_id
        ):
            raise ValueError("Provide a loan ID for repayments only")
        if self.loan_id is not None and not 0 < int(self.loan_id) < 2**256:
            raise ValueError("Invalid loan ID")
        return self


class Campaign(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["campaign"]
    scenarios: Annotated[list[Scenario], Field(min_length=1, max_length=6)]
    count: Annotated[int, Field(strict=True, ge=1, le=8)]
    seed: Annotated[int, Field(strict=True, ge=0, lt=2**31)]
    pace_percent: Annotated[int, Field(strict=True, ge=50, le=200)] = 100
    delay_ms: Annotated[int, Field(strict=True, ge=0, le=500)] = 0

    @property
    def planned(self):
        return self.count * sum(
            3 if scenario == "S5" else 1 for scenario in self.scenarios
        )

    @model_validator(mode="after")
    def limits(self):
        choices = set(self.scenarios)
        if len(choices) != len(self.scenarios) or self.planned > 32:
            raise ValueError(
                "Use distinct scenarios and at most 32 planned transactions"
            )
        if self.count < 3 and "S4" in choices:
            raise ValueError("New recipients requires a count of at least 3")
        if self.count < 2 and choices & {"S3", "S6"}:
            raise ValueError("Bursts and repeated loans require a count of at least 2")
        return self


LabRequest = Annotated[Manual | Campaign, Field(discriminator="kind")]


class Wallet(BaseModel):
    id: str
    address: Address
    role: Literal["actor", "recipient"]
    token_balance_raw: Raw
    eth_balance_wei: Raw
    allowance_raw: Raw


class Contract(BaseModel):
    name: str
    address: Address


class Wallets(Versioned):
    chain_id: Literal[31337]
    block_number: int
    token_decimals: int
    token_symbol: str
    loan_limit_raw: Raw
    pool_balance_raw: Raw
    wallets: list[Wallet]
    contracts: list[Contract]


class Loan(BaseModel):
    loan_id: Raw
    principal_raw: Raw
    outstanding_raw: Raw


class WalletDetail(Versioned):
    block_number: int
    loans: list[Loan]
    transactions: list[Transaction]
    total: int
    offset: int
    limit: int


class Stage(BaseModel):
    state: Literal["PENDING", "COMPLETE", "FAILED", "INCOMPLETE", "NOT_APPLICABLE"]
    at: AwareDatetime | None = None


class PredictionPreview(BaseModel):
    model_version: str
    risk_score: float
    severity: Severity
    elevated_threshold: float
    critical_threshold: float


class AlertPreview(BaseModel):
    alert_id: Hash
    severity: AlertSeverity


class ProofPreview(BaseModel):
    status: ProofStatus
    anchor_tx_hash: Hash | None
    anchor_block: int | None
    submitted_at: AwareDatetime | None
    confirmed_at: AwareDatetime | None


class Step(BaseModel):
    position: int
    operation: Operation
    actor: Address
    recipient: Address | None
    amount_raw: Raw
    loan_id: Raw | None
    state: Literal["PREPARING", "SUBMITTED", "MINED", "FAILED", "INCOMPLETE"]
    error: str | None
    tx_hash: Hash | None
    block_number: int | None
    block_timestamp: AwareDatetime | None
    event_id: EventID | None
    revision: int | None
    canonical: bool | None
    prediction: PredictionPreview | None
    alert: AlertPreview | None
    proof: ProofPreview | None
    stages: dict[str, Stage]


class RunSummary(Versioned):
    run_id: UUID
    request: LabRequest
    status: Literal["QUEUED", "RUNNING", "SUCCEEDED", "FAILED"]
    planned_transactions: int
    created_at: AwareDatetime
    started_at: AwareDatetime | None
    finished_at: AwareDatetime | None
    error: str | None


class Run(RunSummary):
    steps: list[Step]
    successful: int
    failed: int
    incomplete: int
    skipped: int
