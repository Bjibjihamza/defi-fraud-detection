"""Read-only ML evaluation, data quality and distribution shift.

Static results come from the report that machine_learning/report.py builds offline from the
frozen artifacts. Live measurements use stored records inside a read-only snapshot. Live
events have no ground truth, so no accuracy, precision or recall is ever computed for them.
"""

import hashlib
import json
import logging
from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import UTC, datetime
from functools import lru_cache
from math import isclose
from pathlib import Path
from typing import Literal, get_args

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import AwareDatetime, BaseModel

from backend import store
from backend.investigation import METADATA
from backend.schemas import ErrorMessage, EventID, FeatureValue, Operation, Severity, Versioned
from processing.feature_engineering import calculate_features

LOG = logging.getLogger(__name__)
REPORT = Path("/workspace/ml-report")
OPERATIONS = ("PAYMENT", "LOAN_ISSUED", "LOAN_REPAID")
REFERENCE = "validation"
QUANTILES = (0.05, 0.25, 0.5, 0.75, 0.95)
RECOMPUTED = 1000
Candidate = Literal[
    "global_iforest", "per_operation_iforest", "random_forest", "statistical_rule"
]
Scope = Literal["ALL", "PAYMENT", "LOAN_ISSUED", "LOAN_REPAID"]
Feature = Literal[
    "amount", "tx_count_1min", "tx_count_1h", "avg_amount", "amount_ratio",
    "unique_recipients", "new_recipient", "time_since_last_tx", "active_loans",
    "history_missing",
]  # fmt: skip
Matrix = list[list[int]]


def uncached(response: Response):
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/ml",
    dependencies=[Depends(uncached)],
    tags=["Machine Learning and Data Quality"],
    responses={503: {"model": ErrorMessage}},
)


class Report(Versioned):
    """Every static answer names the report it came from."""

    generated_at: AwareDatetime
    report_sha256: str
    model_version: str


class Metric(BaseModel):
    count: int
    normal: int
    anomalous: int
    precision: float | None
    recall: float | None
    f1: float | None
    pr_auc_average_precision: float | None
    false_positive_rate: float | None
    flag_rate: float
    confusion_matrix: Matrix


class Levels(BaseModel):
    elevated: Metric
    critical: Metric


class Cutoffs(BaseModel):
    elevated: float
    critical: float
    validation_normals: int


class ModelFacts(BaseModel):
    version: str
    kind: Candidate
    sha256: str
    metadata_sha256: str
    frozen_at: AwareDatetime
    features: list[str]
    model_columns: int
    parameters: dict[str, int | float | str | bool]
    isolation_forest_parameters: dict[str, int | float | str | bool]
    seed: int
    leaves: int
    preprocessing: dict[str, str]
    training_medians: dict[str, float]
    libraries: dict[str, str]
    selection_rule: str
    score_scale: str
    thresholds: dict[str, float]
    calibration: dict[Operation, Cutoffs]
    training_provenance: dict[str, str]
    validation: dict[Candidate, Levels]


class ModelReport(Report):
    model: ModelFacts


class Curve(BaseModel):
    distinct_scores: int
    points: list[list[int | float]]


class ScopeResult(Levels):
    roc_auc: float | None
    curve: Curve | None
    sweep: list[list[int | float]]
    histogram: dict[str, list[int]]
    raw_quantiles: dict[str, list[float] | None]


class CandidateResult(BaseModel):
    result: ScopeResult
    operations: dict[Operation, Levels]
    scenarios: dict[str, Levels]
    campaign_range: dict[str, dict[str, list[float]]]
    recall_at_matched_fpr: dict[str, float]


class OriginalModel(BaseModel):
    thresholds: dict[str, float]
    elevated: Metric
    critical: Metric
    by_operation: dict[Operation, Metric]


class ScoreRange(BaseModel):
    count: int
    risk_p05_p50_p95: list[float]
    elevated_flag_rate: float


class Shuffle(BaseModel):
    observed: float
    shuffle_mean: float
    shuffle_p025_p975: list[float]


class Original(BaseModel):
    model_version: str
    artifact_sha256: str
    events: int
    anomalous: int
    campaigns: int
    models: dict[str, OriginalModel]
    normal_score_ranges: dict[Operation, dict[str, ScoreRange]]
    label_shuffle: dict[str, Shuffle]


class Evaluation(Report):
    scope: Scope
    selected: Candidate
    thresholds: dict[str, float]
    events: int
    normal: int
    anomalous: int
    campaigns: int
    test_sha256: str
    results_sha256: str
    models: dict[Candidate, CandidateResult]
    original: Original


class OperationCount(BaseModel):
    events: int
    anomalous: int


class Dataset(BaseModel):
    key: str
    name: str
    experiment: Literal["ORIGINAL", "REVISED"]
    events: int
    normal: int
    anomalous: int
    campaigns: int
    warmup_events: int
    wallets: int
    seed: int
    operations: dict[Operation, OperationCount]
    scenarios: dict[str, int]
    context_missing: int
    missing: dict[str, int]
    sha256: str
    labels_sha256: str


class Check(BaseModel):
    """Passed only when passed equals total. RECORDED was not repeated for the report."""

    id: str
    dimension: str
    title: str
    passed: int
    total: int
    unit: str
    source: str
    evidence: Literal["EXECUTED", "RECORDED"]
    checked_at: AwareDatetime
    note: str | None


class UnavailableCheck(BaseModel):
    dimension: str
    title: str
    reason: str


class Datasets(Report):
    datasets: list[Dataset]
    checks: list[Check]
    unavailable_checks: list[UnavailableCheck]


class Distribution(BaseModel):
    count: int
    missing: int
    true: int | None = None
    quantiles: list[float] | None = None
    histogram: list[int] | None = None


class Group(Distribution):
    split: str
    operation: Scope
    label: int | None


class FeatureReport(Report):
    feature: Feature
    logarithmic: bool
    edges: list[float] | None
    groups: list[Group]


class Importance(BaseModel):
    feature: str
    impurity: float
    permutation_mean: float
    permutation_min: float
    permutation_max: float


class Importances(BaseModel):
    baseline_average_precision: float
    repeats: int
    test_events: int
    features: list[Importance]


class Background(BaseModel):
    events: int
    mean_output: float


class Attribution(BaseModel):
    backgrounds: dict[Operation, Background]
    largest_additivity_error: float
    events: int


class Explainability(Report):
    importance: Importances
    attribution: Attribution | None


class Contribution(BaseModel):
    feature: str
    value: FeatureValue
    contribution: float


class Explanation(Versioned):
    """Attribution of the raw model output. It does not add up to the 0-100 score."""

    event_id: EventID
    revision: int
    model_version: str
    state: Literal["AVAILABLE", "NOT_COMPUTED"]
    generated_at: AwareDatetime
    background: Background | None = None
    raw_output: float | None = None
    raw_cutoffs: Cutoffs | None = None
    contributions: list[Contribution] | None = None


class Coverage(Report):
    """How many current predictions have an explanation for their exact stored values."""

    predictions: int
    explained: int
    not_explained: int
    latest_scored_at: AwareDatetime | None
    first_not_explained_at: AwareDatetime | None


class LiveCheck(BaseModel):
    id: str
    dimension: str
    title: str
    passed: int
    total: int
    unit: str
    source: str
    note: str | None = None


class Timing(BaseModel):
    id: str
    title: str
    count: int
    p50_ms: float | None
    p95_ms: float | None
    maximum_ms: float | None
    note: str | None = None


class LiveQuality(Versioned):
    measured_at: AwareDatetime
    events: int
    checks: list[LiveCheck]
    missing: dict[str, int]
    context_missing: int
    late_sessions: int
    timings: list[Timing]
    labels_available: Literal[False] = False


class Comparison(BaseModel):
    feature: Feature
    operation: Operation
    live: Distribution
    reference: Distribution
    distance: float | None


class EarlierSample(BaseModel):
    events: int
    severities: dict[Severity, int]


class LiveOperation(BaseModel):
    events: int
    severities: dict[Severity, int]
    scores: list[int]
    reference_scores: list[int]


class Shift(Report):
    measured_at: AwareDatetime
    events: int
    first_block_time: AwareDatetime | None
    last_block_time: AwareDatetime | None
    reference: Literal["validation"] = REFERENCE
    operations: dict[Operation, LiveOperation]
    edges: dict[Feature, list[float] | None]
    logarithmic: list[Feature]
    comparisons: list[Comparison]
    earlier: dict[Operation, EarlierSample]
    labels_available: Literal[False] = False


def consistent(metric):
    """Every derived rate must follow from the four counts."""
    (tn, fp), (fn, tp) = metric["confusion_matrix"]
    pairs = [(metric["flag_rate"], tp + fp, tn + fp + fn + tp)]
    if fp + tn:
        pairs.append((metric["false_positive_rate"], fp, fp + tn))
    if tp + fn:
        pairs += [(metric["recall"], tp, tp + fn), (metric["f1"], 2 * tp, 2 * tp + fp + fn)]
        if tp + fp:
            pairs.append((metric["precision"], tp, tp + fp))
    return (metric["normal"], metric["anomalous"], metric["count"]) == (
        tn + fp, fn + tp, tn + fp + fn + tp,
    ) and all(isclose(value, top / bottom, abs_tol=1e-9) for value, top, bottom in pairs)  # fmt: skip


def matches_model(report, metadata):
    """The report must describe the mounted frozen model and agree with itself."""
    model, results = report["model"], report["evaluation"]
    shas = {item["key"]: (item["sha256"], item["labels_sha256"]) for item in report["datasets"]}
    trained = metadata["training_provenance"]
    facts = (
        (model["version"], metadata["model_version"]),
        (model["kind"], metadata["selected_model"]),
        (model["features"], metadata["feature_order"]),
        (model["thresholds"], metadata["thresholds"]),
        (model["parameters"], metadata["parameters"][metadata["selected_model"]]),
        (model["calibration"], metadata["raw_cutoffs_exclusive"][metadata["selected_model"]]),
        (model["training_provenance"], trained),
        (shas["original_train"][0], trained["normal_training"]),
        (shas["supervised"], (trained["supervised_training"], trained["supervised_labels"])),
        (shas["validation"], (trained["validation"], trained["validation_labels"])),
        (shas["test"][0], results["test_sha256"]),
    )
    for candidate in results["models"].values():
        for scope in candidate["scopes"].values():
            sweep = {point[0]: point[1:] for point in scope["sweep"]}
            for level, cutoff in metadata["thresholds"].items():
                counts = [count for row in scope[level]["confusion_matrix"] for count in row]
                if not consistent(scope[level]) or sweep[cutoff] != counts:
                    return False
    return all(first == second for first, second in facts)


# The cache key is the complete file content. Timestamps and sizes can stay the same when a
# file is replaced, so they are never used to decide that a cached result is still valid.
@lru_cache(maxsize=2)
def verified(content, metadata):
    report = json.loads(content)
    body = {key: value for key, value in report.items() if key != "report_sha256"}
    digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    if (
        report["schema_version"] != 1
        or digest != report["report_sha256"]
        or hashlib.sha256(metadata).hexdigest() != report["model"]["metadata_sha256"]
        or not matches_model(report, json.loads(metadata))
    ):
        raise ValueError("The report does not match its checksum or the frozen model")
    # Check the shape once here, so that a wrong report cannot fail halfway through a page.
    ModelReport.model_validate(source(report) | {"model": report["model"]})
    Datasets.model_validate(datasets_body(report))
    Explainability.model_validate(explainability_body(report))
    for scope in ("ALL", *OPERATIONS):
        Evaluation.model_validate(evaluation_body(report, scope))
    for name in get_args(Feature):
        FeatureReport.model_validate(feature_body(report, name))
        for operation in OPERATIONS:
            reference(report, name, operation)
    return report


@lru_cache(maxsize=2)
def parsed(content):
    return json.loads(content)


INVALID = (ValueError, KeyError, TypeError, AttributeError, IndexError, StopIteration, RecursionError)


def load_report():
    try:
        content = (REPORT / "report.json").read_bytes()
    except OSError:
        raise HTTPException(503, "The evaluation report has not been built") from None
    try:
        return verified(content, METADATA.read_bytes())
    except OSError:
        raise HTTPException(503, "The frozen model metadata cannot be read") from None
    except INVALID:
        LOG.warning("ml_report_rejected")
        raise HTTPException(
            503, "The evaluation report is damaged or belongs to another model"
        ) from None


def load_explanations(report):
    """The report records the checksum of the explanations it was built with."""
    try:
        content = (REPORT / "explanations.json").read_bytes()
    except OSError:
        raise HTTPException(503, "The stored explanations cannot be read") from None
    if hashlib.sha256(content).hexdigest() != report["explanations_sha256"]:
        raise HTTPException(503, "The stored explanations are damaged or belong to another report")
    return parsed(content)


def explained(stored, row):
    """The stored explanation, only for the exact inputs, score, revision and model."""
    item = stored["items"].get(f"{row['event_id']}@{row['revision']}")
    if (
        item is None
        or stored["model_version"] != row["model_version"]
        or item["features"] != row["features"]
        or item["risk_score"] != row["risk_score"]
    ):
        return None
    return item


def source(report):
    return {
        "generated_at": report["generated_at"],
        "report_sha256": report["report_sha256"],
        "model_version": report["model"]["version"],
    }


@router.get("/model", response_model=ModelReport)
def model():
    report = load_report()
    return source(report) | {"model": report["model"]}


@router.get("/evaluation", response_model=Evaluation)
def evaluation(scope: Scope = "ALL"):
    return evaluation_body(load_report(), scope)


def evaluation_body(report, scope):
    results = report["evaluation"]
    return (
        source(report)
        | results
        | {
            "scope": scope,
            "selected": report["model"]["kind"],
            "thresholds": report["model"]["thresholds"],
            "models": {
                name: values
                | {
                    "result": values["scopes"][scope],
                    "operations": {key: values["scopes"][key] for key in OPERATIONS},
                }
                for name, values in results["models"].items()
            },
            "original": report["original"],
        }
    )


@router.get("/datasets", response_model=Datasets)
def datasets():
    return datasets_body(load_report())


def datasets_body(report):
    return source(report) | {
        key: report[key] for key in ("datasets", "checks", "unavailable_checks")
    }


@router.get("/features", response_model=FeatureReport)
def feature(name: Feature = Query()):
    return feature_body(load_report(), name)


def feature_body(report, name):
    return source(report) | {"feature": name} | report["features"][name]


@router.get("/explainability", response_model=Explainability)
def explainability():
    return explainability_body(load_report())


def explainability_body(report):
    return source(report) | {
        "importance": report["importance"],
        "attribution": report["attribution"],
    }


@router.get(
    "/explanations/{event_id}",
    response_model=Explanation,
    responses={404: {"model": ErrorMessage}},
)
def explanation(event_id: EventID):
    report = load_report()
    with store.snapshot() as db:
        row = db.execute(
            f"SELECT p.event_id,p.revision,p.model_version,p.features,p.risk_score FROM ({store.PREDICTIONS}) p "
            "WHERE p.event_id=%s AND p.canonical ORDER BY p.scored_at DESC LIMIT 1",
            (event_id,),
        ).fetchone()
    if row is None:
        raise HTTPException(404, "No current prediction is stored for this event")
    stored = load_explanations(report)
    result = {
        "event_id": event_id,
        "revision": row["revision"],
        "model_version": row["model_version"],
        "generated_at": stored["generated_at"],
        "state": "NOT_COMPUTED",
    }
    item = explained(stored, row)
    if item is None:
        return result
    operation = OPERATIONS[item["features"]["operation_type"]]
    return result | {
        "state": "AVAILABLE",
        "background": report["attribution"]["backgrounds"][operation],
        "raw_output": item["raw_output"],
        "raw_cutoffs": report["model"]["calibration"][operation],
        "contributions": [
            {"feature": name, "value": item["features"][name], "contribution": value}
            for name, value in item["contributions"].items()
        ],
    }


def reference(report, name, operation):
    """Normal validation events of one operation: the population that calibrates the score."""
    return next(
        group
        for group in report["features"][name]["groups"]
        if (group["split"], group["operation"], group["label"]) == (REFERENCE, operation, 0)
    )


@router.get("/coverage", response_model=Coverage)
def coverage():
    report = load_report()
    stored = load_explanations(report)
    with store.snapshot() as db:
        rows = db.execute(
            "SELECT p.event_id,p.revision,p.model_version,p.features,p.risk_score,p.scored_at "
            f"FROM ({store.PREDICTIONS}) p WHERE p.canonical"
        ).fetchall()
    without = [row["scored_at"] for row in rows if explained(stored, row) is None]
    return source(report) | {
        "predictions": len(rows),
        "explained": len(rows) - len(without),
        "not_explained": len(without),
        "latest_scored_at": max((row["scored_at"] for row in rows), default=None),
        "first_not_explained_at": min(without, default=None),
    }


def quantile(ordered, share):
    """Linear interpolation between order statistics, as in the offline report."""
    position = share * (len(ordered) - 1)
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def distribution(values, edges):
    present = sorted(float(value) for value in values if value is not None)
    result = {"count": len(values), "missing": len(values) - len(present)}
    if edges is None:
        return result | {"true": int(sum(present))}
    histogram = [0] * (len(edges) - 1)
    inner = edges[1:-1]
    for value in present:
        histogram[bisect_right(inner, value)] += 1
    quantiles = [quantile(present, share) for share in QUANTILES] if present else None
    return result | {"histogram": histogram, "quantiles": quantiles}


def distance(first, second):
    """Largest gap between two cumulative shares over the shared bins, from 0 to 1."""
    totals = [item["count"] - item["missing"] for item in (first, second)]
    if not all(totals):
        return None
    if first.get("true") is not None:
        return abs(first["true"] / totals[0] - second["true"] / totals[1])
    gap = running = 0.0
    for a, b in zip(first["histogram"], second["histogram"], strict=True):
        running += a / totals[0] - b / totals[1]
        gap = max(gap, abs(running))
    return min(gap, 1.0)


LIVE = f"""
    SELECT t.*, e.features, e.context_missing, e.enriched_at,
           s.submitted_at AS session_submitted_at, s.received_at AS session_received_at,
           p.features AS scored_features, p.risk_score, p.severity, p.scored_at, p.scoring_ms,
           p.elevated_threshold, p.critical_threshold, p.model_version
    FROM transactions t JOIN stream_config c USING (chain_id, contract_address)
    LEFT JOIN enriched_transactions e USING (event_id)
    LEFT JOIN sessions s USING (chain_id, tx_hash)
    LEFT JOIN LATERAL (
        SELECT p.* FROM ({store.PREDICTIONS}) p
        WHERE (p.event_id,p.revision)=(t.event_id,t.revision) AND p.canonical
        ORDER BY p.scored_at DESC LIMIT 1
    ) p ON true
    ORDER BY t.block_number,t.tx_index,t.log_index
"""


def live_rows():
    with store.snapshot() as db:
        return db.execute(LIVE).fetchall(), store.network(db)["token_decimals"]


@router.get("/shift", response_model=Shift)
def shift():
    report = load_report()
    rows, _ = live_rows()
    rows = [
        row
        for row in rows
        if row["features"] and row["model_version"] == report["model"]["version"]
    ]
    scopes = report["evaluation"]["models"][report["model"]["kind"]]["scopes"]
    operations = {}
    for operation in OPERATIONS:
        own = [row for row in rows if row["operation"] == operation]
        scores = [0] * 20
        for row in own:
            scores[min(int(row["risk_score"] // 5), 19)] += 1
        operations[operation] = {
            "events": len(own),
            "severities": Counter(row["severity"] for row in own),
            "scores": scores,
            "reference_scores": scopes[operation]["histogram"]["0"],
        }
    comparisons = []
    for name, item in report["features"].items():
        for operation in OPERATIONS:
            expected = reference(report, name, operation)
            values = [row["features"][name] for row in rows if row["operation"] == operation]
            live = distribution(values, item["edges"])
            comparisons.append(
                {
                    "feature": name,
                    "operation": operation,
                    "live": live,
                    "reference": expected,
                    "distance": distance(live, expected),
                }
            )
    times = [row["block_timestamp"] for row in rows]
    return source(report) | {
        "measured_at": datetime.now(UTC),
        "events": len(rows),
        "first_block_time": min(times, default=None),
        "last_block_time": max(times, default=None),
        "operations": operations,
        "edges": {name: item["edges"] for name, item in report["features"].items()},
        "logarithmic": [name for name, item in report["features"].items() if item["logarithmic"]],
        "comparisons": comparisons,
        "earlier": report["earlier_live_sample"],
    }


def equal(first, second):
    if first.keys() != second.keys():
        return False
    return all(
        first[key] == second[key]
        or (
            isinstance(first[key], float)
            and isinstance(second[key], (int, float))
            and isclose(first[key], second[key], rel_tol=1e-12)
        )
        for key in first
    )


def replay(rows, decimals):
    """Recompute features and loan balances from earlier canonical events only."""
    history, debts = defaultdict(list), {}
    matches = checked = repayments = consistent = 0
    for index, row in enumerate(rows):
        actor, loan = row["actor"], row["loan_id"]
        if row["features"] and index >= len(rows) - RECOMPUTED:
            active = sum(owner == actor and debt > 0 for owner, debt in debts.values())
            checked += 1
            matches += equal(
                calculate_features(row, history[actor], active, decimals), row["features"]
            )
        if row["operation"] == "LOAN_ISSUED":
            debts[loan] = actor, row["amount_raw"]
        elif row["operation"] == "LOAN_REPAID":
            repayments += 1
            owner, debt = debts.get(loan, (None, 0))
            consistent += (
                owner == actor and debt - row["amount_raw"] == row["remaining_debt_raw"]
            )
            debts[loan] = actor, row["remaining_debt_raw"]
        history[actor].append(row)
    return (matches, checked), (consistent, repayments)


def timing(key, title, values, note=None):
    ordered = sorted(value.total_seconds() * 1000 if hasattr(value, "total_seconds") else value
                     for value in values)  # fmt: skip
    return {
        "id": key,
        "title": title,
        "count": len(ordered),
        "p50_ms": quantile(ordered, 0.5) if ordered else None,
        "p95_ms": quantile(ordered, 0.95) if ordered else None,
        "maximum_ms": ordered[-1] if ordered else None,
        "note": note,
    }


def band(row):
    if row["risk_score"] >= row["critical_threshold"]:
        return "CRITICAL"
    return "ELEVATED" if row["risk_score"] >= row["elevated_threshold"] else "NORMAL"


@router.get("/quality", response_model=LiveQuality)
def quality():
    names = {*get_args(Feature), "operation_type"}  # Works without the report.
    rows, decimals = live_rows()
    enriched = [row for row in rows if row["features"]]
    scored = [row for row in enriched if row["scored_features"]]
    sessions = [row for row in rows if row["session_received_at"]]
    late = sum(row["session_received_at"] > row["context_deadline"] for row in sessions)
    features, loans = replay(rows, decimals)
    unit = 10**decimals

    def valid(row):
        values = row["features"]
        return (
            values.keys() == names
            and OPERATIONS[values["operation_type"]] == row["operation"]
            and isclose(values["amount"], int(row["amount_raw"]) / unit, rel_tol=1e-12)
            and all(value is None or value >= 0 for value in values.values())
        )

    def check(key, dimension, title, passed, total, unit, source, note=None):
        return {
            "id": key,
            "dimension": dimension,
            "title": title,
            "passed": passed,
            "total": total,
            "unit": unit,
            "source": source,
            "note": note,
        }

    stored = "Canonical records in PostgreSQL"
    checks = [
        check("enriched", "Completeness", "Events with stored features", len(enriched), len(rows), "events", stored),
        check("scored", "Completeness", "Events with a stored prediction", len(scored), len(rows), "events", stored),
        check("context", "Completeness", "Events enriched with session context",
              sum(not row["context_missing"] for row in enriched), len(enriched), "events", stored,
              "A missing session is marked and does not change the 11 model inputs."),
        check("schema", "Validity", "Features match the schema, operation and amount",
              sum(map(valid, enriched)), len(enriched), "feature vectors", stored),
        check("unique", "Uniqueness", "Distinct chain, transaction and log positions",
              len({(row["chain_id"], row["tx_hash"], row["log_index"]) for row in rows}), len(rows), "events", stored),
        check("replay", "Consistency", "Features equal a recomputation from earlier events", *features, "feature vectors",
              "Shared feature code", f"Recomputed now for the latest {RECOMPUTED:,} events at most."),
        check("inputs", "Consistency", "Model inputs equal the enriched features",
              sum(row["features"] == row["scored_features"] for row in scored), len(scored), "predictions", stored),
        check("bands", "Consistency", "Severity follows from the score and thresholds",
              sum(band(row) == row["severity"] for row in scored), len(scored), "predictions", stored),
        check("loans", "Consistency", "Repayments continue the recorded loan balance", *loans, "repayments", stored),
    ]  # fmt: skip
    return {
        "measured_at": datetime.now(UTC),
        "events": len(rows),
        "checks": checks,
        "missing": {
            name: sum(row["features"].get(name) is None for row in enriched) for name in sorted(names)
        },
        "context_missing": sum(row["context_missing"] for row in enriched),
        "late_sessions": late,
        "timings": [
            timing("session", "Session submitted to received",
                   [row["session_received_at"] - row["session_submitted_at"] for row in sessions],
                   "A stored session waits until the producer reads its file."),
            timing("enrich", "Event received to enriched",
                   [row["enriched_at"] - row["received_at"] for row in enriched],
                   "Waits for the session or its deadline."),
            timing("score", "Enriched to scored",
                   [row["scored_at"] - row["enriched_at"] for row in scored],
                   "The slowest events were stored before the ML worker was first started."),
            timing("inference", "Model inference", [row["scoring_ms"] for row in scored]),
        ],
    }  # fmt: skip
