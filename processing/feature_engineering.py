"""Deterministic point-in-time features shared by online and later offline callers."""

from datetime import timedelta
from decimal import Decimal, localcontext

from ingestion.schemas import OPERATION_TYPES


def calculate_features(event, history, active_loans, decimals):
    """Compute features from the actor's chronological prefix in the same deployment.

    The ordering tuple resolves ties within a block. History can include newer rows,
    which are excluded before any aggregation. Active loans is the count just before
    the current operation. Inputs use timezone-aware datetimes and integer raw units.
    """
    position = (event["block_number"], event["tx_index"], event["log_index"])
    timestamp = event["block_timestamp"]
    past = [
        row
        for row in history
        if (row["block_number"], row["tx_index"], row["log_index"]) < position
        and row["block_timestamp"] <= timestamp
    ]
    recent = [
        row for row in past if row["block_timestamp"] >= timestamp - timedelta(hours=1)
    ]
    same_type = [
        row["amount_raw"] for row in past if row["operation"] == event["operation"]
    ]
    recipient = event["recipient"]
    with localcontext() as context:
        context.prec = 100
        unit = Decimal(10) ** decimals
        amount = Decimal(event["amount_raw"]) / unit
        average = (
            sum(map(Decimal, same_type), Decimal(0)) / len(same_type) / unit
            if same_type
            else None
        )
        ratio = amount / average if average else None

    return {
        "amount": float(amount),
        "tx_count_1min": sum(
            row["block_timestamp"] >= timestamp - timedelta(minutes=1) for row in recent
        ),
        "tx_count_1h": len(recent),
        "avg_amount": float(average) if average is not None else None,
        "amount_ratio": float(ratio) if ratio is not None else None,
        "unique_recipients": len(
            {row["recipient"] for row in recent if row["recipient"] is not None}
        ),
        "new_recipient": recipient is not None
        and all(row["recipient"] != recipient for row in past),
        "time_since_last_tx": (
            timestamp - max(row["block_timestamp"] for row in past)
        ).total_seconds()
        if past
        else None,
        "active_loans": active_loans,
        "operation_type": OPERATION_TYPES[event["operation"]],
        "history_missing": not same_type,
    }
