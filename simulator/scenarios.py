"""Build seeded plans for the six DeFi scenarios, using integer token units."""

from dataclasses import dataclass
from random import Random

from web3 import Web3

SCENARIOS = ("S1", "S2", "S3", "S4", "S5", "S6")
ANOMALOUS = frozenset({"S2", "S3", "S4", "S6"})


@dataclass(frozen=True)
class Action:
    scenario: str
    actor: str
    operation: str
    amount: int
    interval: int
    recipient: str | None = None
    loan_ref: int | None = None


def build_plan(seed, scenarios, count, actors, recipients, decimals, loan_limit):
    rng = Random(seed)
    unit = 10**decimals
    payment_actor, loan_actor = rng.sample(actors, 2)
    plan = []
    loan_ref = 0
    new_recipient_base = rng.getrandbits(144) << 16
    for scenario in scenarios:
        for index in range(count):
            if scenario in ("S1", "S2", "S3", "S4"):
                amount = (
                    rng.randint(800, 1_500) if scenario == "S2" else rng.randint(5, 60)
                )
                interval = rng.randint(75, 120)
                recipient = rng.choice(recipients)
                if scenario == "S3" and index > 0:
                    interval = rng.randint(1, 3)
                if scenario == "S4":
                    recipient = Web3.to_checksum_address(
                        f"0x{new_recipient_base + index + 1:040x}"
                    )
                plan.append(
                    Action(
                        scenario,
                        payment_actor,
                        "PAYMENT",
                        amount * unit,
                        interval,
                        recipient,
                    )
                )
            elif scenario == "S5":
                loan_ref += 1
                amount = rng.randint(100, 250) * unit
                amount = min(amount, loan_limit)
                if amount < 2:
                    raise ValueError(
                        "S5 requires a loan limit of at least two raw token units"
                    )
                partial = amount // 3 or 1
                plan.extend(
                    (
                        Action(
                            scenario,
                            loan_actor,
                            "LOAN_ISSUED",
                            amount,
                            90,
                            loan_ref=loan_ref,
                        ),
                        Action(
                            scenario,
                            loan_actor,
                            "LOAN_REPAID",
                            partial,
                            60,
                            loan_ref=loan_ref,
                        ),
                        Action(
                            scenario,
                            loan_actor,
                            "LOAN_REPAID",
                            amount - partial,
                            60,
                            loan_ref=loan_ref,
                        ),
                    )
                )
            else:
                loan_ref += 1
                amount = min(rng.randint(100, 200) * unit, loan_limit)
                plan.append(
                    Action(
                        scenario,
                        loan_actor,
                        "LOAN_ISSUED",
                        amount,
                        4,
                        loan_ref=loan_ref,
                    )
                )
    return plan
