"""Generate synthetic offline campaigns and labels with point-in-time DeFi features."""

import argparse
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from random import Random

from ingestion.schemas import OnchainEvent, Session
from processing.feature_engineering import calculate_features

SOURCE = "synthetic_offline"
CHAIN_ID = 313370004
DECIMALS = 18
CENT = 10**16
SPLITS = {"train": (10_000, 8), "validation": (2_000, 4), "test": (3_000, 6)}
ANOMALOUS = {"S2", "S3", "S4", "S6"}


@dataclass(frozen=True)
class Action:
    timestamp: datetime
    actor: str
    scenario: str
    operation: str
    amount: int
    scored: bool
    recipient: str | None = None
    loan_id: int | None = None
    debt: int | None = None


def utc(timestamp):
    return timestamp.isoformat(timespec="seconds").replace("+00:00", "Z")


def hex_id(rng, size):
    return f"0x{rng.getrandbits(size * 4):0{size}x}"


def json_line(stream, record):
    stream.write(json.dumps(record, separators=(",", ":"), allow_nan=False) + "\n")


def wallet_history(rng, identities, actor, index, start, count, anomalies, market):
    """Mix ordinary activity with episodic deviations on the same wallet."""
    now = start + timedelta(seconds=rng.randrange(1800))
    familiar = [hex_id(identities, 40) for _ in range(rng.randint(3, 14))]
    novel_rate = rng.uniform(0.04, 0.24)
    payment_median = rng.uniform(16, 105) * market
    cadence = rng.uniform(55, 570) / market
    loan_median = rng.uniform(65, 210) * market
    loan_number = index * 1_000_000
    history = []

    def payment(scenario, scored, gap):
        nonlocal now
        now += timedelta(seconds=gap)
        amount = rng.lognormvariate(0, 0.67) * payment_median
        if rng.random() < 0.10:
            amount *= rng.uniform(1.4, 3.4)  # Benign large payments.
        if scenario == "S2":
            amount *= rng.lognormvariate(0.85, 0.47)
        novelty = (
            min(0.88, novel_rate + rng.uniform(0.24, 0.65))
            if scenario == "S4"
            else novel_rate
        )
        if rng.random() < novelty:
            recipient = hex_id(identities, 40)
            familiar.append(recipient)
        else:
            recipient = rng.choice(familiar)
        history.append(
            Action(
                now,
                actor,
                scenario,
                "PAYMENT",
                max(1, round(amount * 100)) * CENT,
                scored,
                recipient=recipient,
            )
        )

    def loan_episode(scenario, scored):
        nonlocal now, loan_number
        repeat = (
            rng.randint(2, 4) if scenario == "S6" else (2 if rng.random() < 0.19 else 1)
        )
        loans = []
        for number in range(repeat):
            if number:
                now += timedelta(
                    seconds=max(
                        1,
                        round(
                            rng.lognormvariate(3.4 if scenario == "S6" else 4.6, 0.9)
                        ),
                    )
                )
            loan_number += 1
            cents = min(
                50_000, max(100, round(100 * loan_median * rng.lognormvariate(0, 0.43)))
            )
            principal = cents * CENT
            loans.append((loan_number, cents))
            history.append(
                Action(
                    now,
                    actor,
                    scenario,
                    "LOAN_ISSUED",
                    principal,
                    scored,
                    loan_id=loan_number,
                )
            )
        for loan_id, cents in loans:
            partial = rng.randint(cents // 4, 3 * cents // 4)
            parts = (partial, cents - partial) if rng.random() < 0.78 else (cents,)
            remaining = cents
            for payment_cents in parts:
                now += timedelta(
                    seconds=max(20, round(cadence * rng.lognormvariate(0.65, 0.86)))
                )
                remaining -= payment_cents
                history.append(
                    Action(
                        now,
                        actor,
                        "S5",
                        "LOAN_REPAID",
                        payment_cents * CENT,
                        scored,
                        loan_id=loan_id,
                        debt=remaining * CENT,
                    )
                )

    def episode(scored):
        nonlocal now
        gap = max(1, round(cadence * rng.lognormvariate(0, 1.03)))
        if scored and anomalies and rng.random() < 0.20:
            scenario = rng.choices(("S2", "S3", "S4", "S6"), (0.28, 0.27, 0.24, 0.21))[
                0
            ]
        else:
            scenario = "S5" if rng.random() < 0.15 else "S1"
        if scenario in ("S5", "S6"):
            now += timedelta(seconds=gap)
            loan_episode(scenario, scored)
            return
        # Ordinary borrowers and payers also batch transactions and try new recipients.
        batch = (
            rng.randint(2, 5)
            if scenario == "S3"
            else (rng.randint(2, 4) if scenario == "S4" or rng.random() < 0.14 else 1)
        )
        payment(scenario, scored, gap)
        for _ in range(1, batch):
            log_gap = 2.6 if scenario == "S3" else (3.8 if scenario == "S1" else 4.3)
            payment(scenario, scored, max(1, round(rng.lognormvariate(log_gap, 1.05))))

    # Complete warm-up episodes before this wallet contributes scored events.
    warmup_target = rng.randint(12, 21)
    while len(history) < warmup_target:
        episode(False)
    warmup_count = len(history)
    while len(history) < warmup_count + count:
        episode(True)
    return history[: warmup_count + count]


def campaign(seed, records, anomalous):
    rng = Random(seed)
    identities = Random(seed ^ 0x85B7_47A1)
    campaign_id = hex_id(identities, 32)
    contract = hex_id(identities, 40)
    start = datetime(2026, 1, 1, tzinfo=UTC) + timedelta(
        seconds=rng.randrange(180 * 86400)
    )
    market = rng.uniform(0.75, 1.30)
    wallet_count = min(records, rng.randint(9, 17))
    actors = [hex_id(identities, 40) for _ in range(wallet_count)]
    sessions = {
        actor: (hex_id(identities, 32), hex_id(identities, 16)) for actor in actors
    }
    actions = []
    quotient, remainder = divmod(records, wallet_count)
    for index, actor in enumerate(actors):
        actions.extend(
            wallet_history(
                rng,
                identities,
                actor,
                index,
                start,
                quotient + (index < remainder),
                anomalous,
                market,
            )
        )
    actions.sort(key=lambda action: action.timestamp)
    history = defaultdict(list)
    loans = defaultdict(dict)
    for block, action in enumerate(actions, 1):
        tx_hash = hex_id(identities, 64)
        event = OnchainEvent(
            schema_version=1,
            chain_id=CHAIN_ID,
            tx_hash=tx_hash,
            block_number=block,
            block_hash=hex_id(identities, 64),
            log_index=1,
            tx_index=0,
            block_timestamp=utc(action.timestamp),
            contract_address=contract,
            operation=action.operation,
            actor=action.actor,
            recipient=action.recipient,
            amount_raw=str(action.amount),
            loan_id=action.loan_id,
            remaining_debt_raw=str(action.debt) if action.debt is not None else None,
        )
        session = None
        if identities.random() >= 0.04:
            session_id, device_id = sessions[action.actor]
            session = Session(
                schema_version=1,
                chain_id=CHAIN_ID,
                tx_hash=tx_hash,
                session_id=session_id,
                device_id=device_id,
                submitted_at=utc(
                    action.timestamp - timedelta(seconds=identities.randint(0, 3))
                ),
            )
        prefix = history[action.actor]
        active = loans[action.actor]
        feature_input = event.model_dump() | {
            "block_timestamp": action.timestamp,
            "amount_raw": action.amount,
        }
        if action.scored:
            features = calculate_features(feature_input, prefix, len(active), DECIMALS)
            payload = event.model_dump() | {
                "kind": "upsert",
                "message_id": f"enriched:{event.event_id}:{event.revision}",
                "event_id": event.event_id,
                "context_missing": session is None,
                "session": session.model_dump(
                    include={"session_id", "device_id", "submitted_at"}
                )
                if session
                else None,
                "features": features,
            }
            truth = {
                "event_id": event.event_id,
                "scenario": action.scenario,
                "label": int(action.scenario in ANOMALOUS),
            }
        else:
            payload = truth = None
        if action.operation == "LOAN_ISSUED":
            active[action.loan_id] = action.amount
        elif action.operation == "LOAN_REPAID":
            assert active[action.loan_id] - action.amount == action.debt
            if action.debt:
                active[action.loan_id] = action.debt
            else:
                del active[action.loan_id]
        prefix.append(feature_input)
        yield campaign_id, event, session, payload, truth


def write_split(directory, seeds, size, anomalous):
    directory.mkdir(parents=True, exist_ok=False)
    stats = {
        "campaigns": [],
        "labels": Counter(),
        "scenarios": Counter(),
        "operations": Counter(),
    }
    quotient, remainder = divmod(size, len(seeds))
    with (
        (directory / "events.jsonl").open("w") as events,
        (directory / "sessions.jsonl").open("w") as sessions,
        (directory / "enriched.jsonl").open("w") as enriched,
        (directory / "ground_truth.jsonl").open("w") as labels,
    ):
        for index, campaign_seed in enumerate(seeds):
            count = quotient + (index < remainder)
            warmup = 0
            for campaign_id, event, session, payload, truth in campaign(
                campaign_seed, count, anomalous
            ):
                json_line(events, event.model_dump())
                if session:
                    json_line(sessions, session.model_dump())
                if payload is None:
                    warmup += 1
                    continue
                json_line(enriched, payload)
                json_line(labels, truth)
                stats["labels"][str(truth["label"])] += 1
                stats["scenarios"][truth["scenario"]] += 1
                stats["operations"][event.operation] += 1
            stats["campaigns"].append(
                {
                    "campaign_id": campaign_id,
                    "seed": campaign_seed,
                    "contract_address": event.contract_address,
                    "scored": count,
                    "warmup": warmup,
                }
            )
    return stats


def generate(output, seed=202604, sizes=None):
    sizes = sizes or {name: config[0] for name, config in SPLITS.items()}
    if any(sizes[name] < count for name, (_, count) in SPLITS.items()):
        raise ValueError("Each split must have at least one scored event per campaign")
    master = Random(seed)
    output.mkdir(parents=True, exist_ok=False)
    manifest = {
        "source": SOURCE,
        "synthetic_chain_id": CHAIN_ID,
        "master_seed": seed,
        "splits": {},
    }
    for split, (_, campaign_count) in SPLITS.items():
        seeds = [master.getrandbits(63) for _ in range(campaign_count)]
        stats = write_split(output / split, seeds, sizes[split], split != "train")
        manifest["splits"][split] = stats
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=202604)
    for split, (size, _) in SPLITS.items():
        parser.add_argument(f"--{split}", type=int, default=size)
    args = parser.parse_args()
    manifest = generate(
        args.output, args.seed, {split: getattr(args, split) for split in SPLITS}
    )
    print(
        json.dumps(
            {split: stats["labels"] for split, stats in manifest["splits"].items()},
            indent=2,
        )
    )
