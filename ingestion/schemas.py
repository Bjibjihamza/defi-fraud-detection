"""Wire contracts shared by the Phase 3 publishers and consumers."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

UINT256_MAX = 2**256 - 1
Hash = Annotated[str, StringConstraints(pattern=r"^0x[0-9a-f]{64}$")]
Address = Annotated[
    str, StringConstraints(pattern=r"^0x[0-9a-fA-F]{40}$", to_lower=True)
]
RawAmount = Annotated[str, StringConstraints(pattern=r"^(0|[1-9][0-9]{0,77})$")]
Label = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9._:-]{1,128}$")]
Position = Annotated[int, Field(ge=0, le=2**31 - 1)]
Block = Annotated[int, Field(ge=0, le=2**63 - 1)]
PositiveBlock = Annotated[int, Field(gt=0, le=2**63 - 1)]


def canonical_utc(timestamp):
    return datetime.fromisoformat(timestamp).isoformat().replace("+00:00", "Z")


Timestamp = Annotated[
    str,
    StringConstraints(pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z$"),
    AfterValidator(canonical_utc),
]
ONCHAIN = "transactions.onchain"
OFFCHAIN = "transactions.offchain"
ENRICHED = "transactions.enriched"
TOPICS = (ONCHAIN, OFFCHAIN, ENRICHED, "alerts.critical")
OPERATION_TYPES = {"PAYMENT": 0, "LOAN_ISSUED": 1, "LOAN_REPAID": 2}


class Record(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    schema_version: Literal[1]
    chain_id: PositiveBlock

    @field_validator("schema_version", mode="before")
    @classmethod
    def validate_version_type(cls, value):
        if type(value) is not int:
            raise ValueError("schema version must be an integer")
        return value


class Session(Record):
    tx_hash: Hash
    session_id: Label
    device_id: Label
    submitted_at: Timestamp

    @property
    def key(self):
        return f"{self.chain_id}:{self.tx_hash}"


class OnchainEvent(Record):
    kind: Literal["event"] = "event"
    tx_hash: Hash
    block_number: Block
    block_hash: Hash
    log_index: Position
    tx_index: Position
    block_timestamp: Timestamp
    contract_address: Address
    operation: Literal["PAYMENT", "LOAN_ISSUED", "LOAN_REPAID"]
    actor: Address
    recipient: Address | None
    amount_raw: RawAmount
    loan_id: Annotated[int, Field(gt=0, le=UINT256_MAX)] | None
    remaining_debt_raw: RawAmount | None = None
    revision: Block = 0

    @model_validator(mode="after")
    def validate_operation(self):
        if not 0 < int(self.amount_raw) <= UINT256_MAX:
            raise ValueError("invalid amount")
        if self.operation == "PAYMENT":
            if (
                self.recipient is None
                or self.loan_id is not None
                or self.remaining_debt_raw is not None
            ):
                raise ValueError("invalid payment fields")
        elif self.recipient is not None or self.loan_id is None:
            raise ValueError("invalid loan fields")
        elif self.operation == "LOAN_REPAID":
            if (
                self.remaining_debt_raw is None
                or int(self.remaining_debt_raw) > UINT256_MAX
            ):
                raise ValueError("invalid outstanding debt")
        elif self.remaining_debt_raw is not None:
            raise ValueError("issuance must omit repayment debt")
        return self

    @property
    def event_id(self):
        return f"{self.chain_id}:{self.tx_hash}:{self.log_index}"

    @property
    def key(self):
        return f"{self.chain_id}:{self.actor}"


class Rewind(Record):
    kind: Literal["rewind"]
    contract_address: Address
    ancestor: Annotated[int, Field(ge=-1, le=2**63 - 1)]
    revision: PositiveBlock

    @property
    def key(self):
        return f"{self.chain_id}:{self.contract_address}"
