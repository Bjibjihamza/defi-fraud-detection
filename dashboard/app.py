"""Streamlit views backed by the local monitoring API."""

import os
from datetime import UTC, datetime, timedelta

import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st

API = os.environ.get("MONITORING_API_URL", "http://api:8000")
COLORS = {"NORMAL": "#62e8c9", "ELEVATED": "#ffcb7d", "CRITICAL": "#ff8596"}
OPERATIONS = {
    "PAYMENT": "Payment",
    "LOAN_ISSUED": "Loan issued",
    "LOAN_REPAID": "Loan repaid",
}
SCENARIOS = {
    "S1": "Normal payments",
    "S2": "High-value payments",
    "S3": "Payment burst",
    "S4": "Payments to new recipients",
    "S5": "Micro-loan cycles",
    "S6": "Repeated loan requests",
}
PAGE_SIZE = 15


class APIError(Exception):
    pass


def request(path, *, method="GET", allow_degraded=False, **kwargs):
    try:
        response = requests.request(method, f"{API}{path}", timeout=(2, 12), **kwargs)
        payload = response.json()
    except (requests.RequestException, ValueError) as error:
        raise APIError(
            "The monitoring API is unavailable. Try again shortly."
        ) from error
    if not response.ok and not (
        allow_degraded and response.status_code == 503 and "status" in payload
    ):
        detail = payload.get("detail")
        raise APIError(
            detail
            if isinstance(detail, str)
            else f"Request failed (HTTP {response.status_code})."
        )
    return payload


@st.cache_data(ttl=6, show_spinner=False)
def current_metrics():
    return request("/metrics")


def raw_amount(raw, decimals):
    # String operations preserve every digit of the on-chain uint256.
    if raw is None:
        return "—"
    if not decimals:
        return raw
    padded = raw.zfill(decimals + 1)
    fraction = padded[-decimals:].rstrip("0")
    return padded[:-decimals] + (f".{fraction}" if fraction else "")


def short(value, size=10):
    return (
        f"{value[:size]}…{value[-6:]}"
        if value and len(value) > size + 7
        else value or "—"
    )


def time_utc(value):
    return (
        datetime.fromisoformat(value).astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")
        if value
        else "—"
    )


def state(record):
    return "Canonical" if record["canonical"] else "Historical"


def heading(title, metrics):
    network = metrics["network"]
    st.caption(f"{network['name']}  ·  Chain {network['chain_id']}  ·  UTC")
    st.title(title)


def render_page(title, body):
    try:
        metrics = current_metrics()
    except APIError as error:
        st.title(title)
        st.error(str(error))
        return
    heading(title, metrics)
    try:
        body(metrics)
    except APIError as error:
        st.error(str(error))


def chart_style(figure, *, height=285):
    figure.update_layout(
        height=height,
        margin={"l": 5, "r": 5, "t": 14, "b": 8},
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font={"color": "#dce8f3"},
        legend={"orientation": "h", "y": -0.22},
        xaxis={"gridcolor": "#27384a"},
        yaxis={"gridcolor": "#27384a", "rangemode": "tozero"},
    )
    return figure


def overview_content(metrics):
    cards = st.columns(4)
    for column, (label, key) in zip(
        cards,
        [
            ("Canonical transactions", "transactions"),
            ("Canonical predictions", "predictions"),
            ("Active alerts", "alerts"),
            ("Confirmed proofs", "confirmed_proofs"),
        ],
        strict=True,
    ):
        column.metric(label, f"{metrics[key]:,}", border=True)

    volume, severity = st.container(key="overview-charts").columns([3, 2])
    with volume:
        st.subheader("Transaction activity")
        st.caption(
            "Canonical operations by block hour, through the latest indexed event."
        )
        if metrics["activity"]:
            frame = pd.DataFrame(metrics["activity"])
            frame["hour"] = pd.to_datetime(frame["hour"], utc=True)
            timeline = frame.pivot(index="hour", columns="operation", values="count")
            timeline = timeline.reindex(
                pd.date_range(timeline.index.min(), timeline.index.max(), freq="h")
            ).fillna(0)
            figure = go.Figure()
            for operation, color in zip(
                OPERATIONS, ["#62e8c9", "#75a7ff", "#bd9cff"], strict=True
            ):
                if operation in timeline:
                    figure.add_bar(
                        x=timeline.index,
                        y=timeline[operation],
                        name=OPERATIONS[operation],
                        marker_color=color,
                    )
            figure.update_layout(barmode="stack", yaxis_title="Operations")
            st.plotly_chart(chart_style(figure), width="stretch", key="activity")
        else:
            st.info("No canonical transactions are indexed yet.")
    with severity:
        st.subheader("Score severity")
        st.caption("Predictions for canonical events.")
        counts = [metrics["severities"].get(label, 0) for label in COLORS]
        if sum(counts):
            figure = go.Figure(
                go.Pie(
                    labels=[label.title() for label in COLORS],
                    values=counts,
                    hole=0.67,
                    sort=False,
                    marker={"colors": list(COLORS.values())},
                    textinfo="percent",
                )
            )
            figure.add_annotation(
                text=f"{sum(counts):,}", showarrow=False, font={"size": 24}
            )
            st.plotly_chart(chart_style(figure), width="stretch", key="severity")
        else:
            st.info("No predictions are available yet.")


def infrastructure(health, metrics=None):
    st.subheader("Infrastructure")
    services = [
        {
            "Service": service.replace("_", " ").title(),
            "Status": detail["status"],
            "Details": detail.get("detail") or "—",
        }
        for service, detail in health["services"].items()
    ]
    checkpoint = metrics["checkpoint"] if metrics else None
    if checkpoint:
        st.caption(
            f"Anvil head {health['latest_block'] if health['latest_block'] is not None else 'unavailable'}"
            f"  ·  Scanned block {checkpoint['scanned_block']}  ·  Published block {checkpoint['published_block']}"
            f"  ·  Checkpoint revision {checkpoint['revision']}"
        )
    st.dataframe(services, hide_index=True, width="stretch")
    lag = health["kafka_lag"]
    st.caption(
        "Kafka consumer lag · "
        + " · ".join(
            f"{group}: {count:,}" if count is not None else f"{group}: unavailable"
            for group, count in lag.items()
        )
    )
    if metrics:
        st.caption(
            f"{metrics['outbox_pending']} queued outbox messages  ·  "
            f"{metrics['rejected_messages']} rejected records  ·  "
            f"{metrics['audit_retries_pending']} audit retries pending"
        )


@st.fragment(run_every="8s")
def overview():
    metrics = None
    try:
        metrics = current_metrics()
    except APIError as error:
        st.title("Overview")
        st.error(str(error))
    else:
        heading("Overview", metrics)
        overview_content(metrics)
    try:
        infrastructure(request("/health", allow_degraded=True), metrics)
    except APIError as error:
        if metrics:
            st.error(str(error))


def paginate(path, key, params):
    signature = tuple(sorted(params.items()))
    if st.session_state.get(f"{key}_filters") != signature:
        st.session_state[f"{key}_filters"] = signature
        st.session_state[f"{key}_offset"] = 0
    offset = st.session_state.get(f"{key}_offset", 0)
    result = request(path, params=params | {"limit": PAGE_SIZE, "offset": offset})
    if offset and offset >= result["total"]:
        offset = max(0, ((result["total"] - 1) // PAGE_SIZE) * PAGE_SIZE)
        st.session_state[f"{key}_offset"] = offset
        result = request(path, params=params | {"limit": PAGE_SIZE, "offset": offset})
    previous, label, following = st.columns([1, 3, 1], vertical_alignment="center")
    if previous.button(
        "Previous", key=f"{key}_previous", disabled=offset == 0, width="stretch"
    ):
        st.session_state[f"{key}_offset"] = offset - PAGE_SIZE
        st.rerun(scope="fragment")
    label.caption(
        f"{offset + 1}–{offset + len(result['items'])} of {result['total']:,}"
        if result["total"]
        else "0 results"
    )
    if following.button(
        "Next",
        key=f"{key}_next",
        disabled=offset + PAGE_SIZE >= result["total"],
        width="stretch",
    ):
        st.session_state[f"{key}_offset"] = offset + PAGE_SIZE
        st.rerun(scope="fragment")
    return result["items"]


def prediction_table(predictions):
    if not predictions:
        st.info("Scoring has not completed for this event.")
        return
    st.dataframe(
        [
            {
                "Revision": row["revision"],
                "Status": state(row),
                "Severity": row["severity"].title(),
                "Risk score": row["risk_score"],
                "Elevated ≥": row["elevated_threshold"],
                "Critical ≥": row["critical_threshold"],
                "Model": row["model_version"],
                "Scored (UTC)": time_utc(row["scored_at"]),
                "Retracted (UTC)": time_utc(row["retracted_at"]),
            }
            for row in predictions
        ],
        hide_index=True,
        width="stretch",
    )


def transactions_content(metrics):
    wallet, tx_hash = st.columns(2)
    address = wallet.text_input("Wallet address", placeholder="0x…", max_chars=42)
    hash_filter = tx_hash.text_input(
        "Transaction hash", placeholder="0x…", max_chars=66
    )
    operation, scope, start, end = st.columns(4)
    operation_filter = operation.selectbox(
        "Operation",
        [None, *OPERATIONS],
        format_func=lambda value: OPERATIONS.get(value, "All operations"),
    )
    scope_filter = scope.selectbox(
        "Record scope", ["canonical", "historical", "all"], format_func=str.title
    )
    start_filter = start.date_input("From (UTC)", value=None)
    end_filter = end.date_input("Through (UTC)", value=None)
    params = {"scope": scope_filter, "chain_id": metrics["network"]["chain_id"]}
    if address.strip():
        params["wallet"] = address.strip()
    if hash_filter.strip():
        params["tx_hash"] = hash_filter.strip().lower()
    if operation_filter:
        params["operation"] = operation_filter
    if start_filter:
        params["start"] = start_filter.isoformat() + "T00:00:00Z"
    if end_filter:
        if start_filter and start_filter > end_filter:
            st.warning("The start date must be on or before the end date.")
            return
        params["end"] = (end_filter + timedelta(days=1)).isoformat() + "T00:00:00Z"
    items = paginate("/transactions", "transactions", params)
    if not items:
        st.info("No transactions match the selected filters.")
        return
    decimals = metrics["network"]["token_decimals"]
    st.dataframe(
        [
            {
                "Block": r["block_number"],
                "Time (UTC)": time_utc(r["block_timestamp"]),
                "Operation": OPERATIONS[r["operation"]],
                "Amount (DUSD)": raw_amount(r["amount_raw"], decimals),
                "Actor": short(r["actor"]),
                "Transaction": short(r["tx_hash"]),
                "Severity": (r["severity"] or "Unscored").title(),
                "Status": state(r),
            }
            for r in items
        ],
        hide_index=True,
        width="stretch",
    )
    chosen = st.selectbox(
        "Inspect transaction",
        items,
        index=None,
        placeholder="Choose a transaction",
        format_func=lambda r: (
            f"Block {r['block_number']} · {short(r['tx_hash'])} · revision {r['revision']}"
        ),
    )
    if chosen:
        event_id, revision = chosen["event_id"], chosen["revision"]
        detail = request(f"/transactions/{event_id}", params={"revision": revision})
        st.subheader("Transaction detail")
        st.write(
            f"{state(detail['transaction'])} · {OPERATIONS[chosen['operation']]} · {raw_amount(chosen['amount_raw'], decimals)} DUSD"
        )
        st.code(chosen["tx_hash"], language=None)
        with st.expander("Event fields and feature snapshot", expanded=True):
            st.json(
                {
                    "event": detail["transaction"],
                    "features": detail["features"],
                    "context_missing": detail["context_missing"],
                }
            )
        st.subheader("Prediction history")
        history = request(f"/transactions/{event_id}/predictions", params={"limit": 15})
        prediction_table(history["items"])
        if history["total"] > len(history["items"]):
            st.caption(
                f"Showing the latest {len(history['items'])} of {history['total']} predictions."
            )
        if detail["orphaned_revisions"]:
            with st.expander("Orphaned revisions"):
                st.json(detail["orphaned_revisions"])


@st.fragment(run_every="10s")
def transactions_page():
    render_page("Transactions", transactions_content)


def alerts_content(metrics):
    st.caption("Review experimental anomaly scores and their audit status.")
    severity, status = st.columns(2)
    severity_filter = severity.selectbox(
        "Severity",
        [None, "ELEVATED", "CRITICAL"],
        format_func=lambda v: v.title() if v else "All alerts",
    )
    status_filter = status.selectbox(
        "Alert status", ["active", "retracted", "all"], format_func=str.title
    )
    filters = {"status": status_filter}
    if severity_filter:
        filters["severity"] = severity_filter
    items = paginate("/alerts", "alerts", filters)
    if not items:
        st.info("No alerts match the selected filters.")
        return
    decimals = metrics["network"]["token_decimals"]
    st.dataframe(
        [
            {
                "Detected (UTC)": time_utc(row["raised_at"]),
                "Severity": row["severity"].title(),
                "Risk score": row["risk_score"],
                "Operation": OPERATIONS[row["operation"]],
                "Amount (DUSD)": raw_amount(row["amount_raw"], decimals),
                "Status": state(row),
                "Audit": (row["proof_status"] or "—").title(),
                "Model": row["model_version"],
            }
            for row in items
        ],
        hide_index=True,
        width="stretch",
    )
    alert = st.selectbox(
        "Inspect alert",
        items,
        index=None,
        placeholder="Choose an alert",
        format_func=lambda row: f"{row['severity'].title()} · {short(row['alert_id'])}",
    )
    if alert:
        detail = request(f"/alerts/{alert['alert_id']}")
        st.subheader("Alert detail")
        prediction_table([detail["prediction"]])
        st.code(detail["transaction"]["tx_hash"], language=None)
        with st.expander("Original event and scoring features"):
            st.json(
                {
                    "transaction": detail["transaction"],
                    "features": detail["prediction"]["features"],
                }
            )
        if detail["proof"]:
            st.write(f"Audit status · {detail['proof']['status'].title()}")
            st.code(detail["proof"]["alert_id"], language=None)


@st.fragment(run_every="10s")
def alerts_page():
    render_page("Fraud Alerts", alerts_content)


def audit_content(_metrics):
    scope, status = st.columns(2)
    scope_filter = scope.selectbox(
        "Proof record scope", ["all", "canonical", "historical"], format_func=str.title
    )
    proof_status = status.selectbox(
        "Anchor status",
        [None, "PENDING", "SUBMITTED", "CONFIRMED", "FAILED"],
        format_func=lambda value: value.title() if value else "All statuses",
    )
    params = {"scope": scope_filter}
    if proof_status:
        params["status"] = proof_status
    items = paginate("/proofs", "proofs", params)
    if items:
        st.dataframe(
            [
                {
                    "Alert": short(row["alert_id"]),
                    "Original tx": short(row["original_tx_hash"]),
                    "Anchor tx": short(row["anchor_tx_hash"]),
                    "Anchor block": row["anchor_block"],
                    "Gas used": row["gas_used"],
                    "Status": row["status"].title(),
                    "Event": state(row),
                }
                for row in items
            ],
            hide_index=True,
            width="stretch",
        )
    else:
        st.info("No audit records match the selected filters.")
    chosen = st.selectbox(
        "Inspect proof",
        items,
        index=None,
        placeholder="Choose a proof",
        format_func=lambda row: f"{row['status'].title()} · {short(row['alert_id'])}",
    )
    if chosen:
        proof = request(f"/proofs/{chosen['alert_id']}")
        st.subheader("Proof detail")
        refs, anchor = st.columns(2)
        with refs:
            st.caption(
                f"Original transaction · block {proof['original_block']} · log {proof['original_log_index']}"
            )
            st.code(proof["original_tx_hash"], language=None)
            st.caption("SHA-256 fingerprint")
            st.code(proof["digest"] or "Pending", language=None)
        with anchor:
            st.caption(
                f"Anchoring transaction · block {proof['anchor_block'] if proof['anchor_block'] is not None else '—'}"
            )
            st.code(proof["anchor_tx_hash"] or "Pending", language=None)
            st.caption("Gas used and effective gas price")
            gas = proof["gas_used"]
            st.write(
                f"{gas:,} gas · {proof['effective_gas_price']} wei per gas"
                if gas is not None
                else "—"
            )
        with st.expander("Anchor metadata"):
            st.json(proof)
    st.subheader("Verify evidence")
    with st.form("verify"):
        alert_id = st.text_input(
            "Alert ID", value=chosen["alert_id"] if chosen else "", max_chars=66
        )
        evidence = st.file_uploader("Evidence JSON", type=["json"])
        verify = st.form_submit_button("Verify file", type="primary")
    if verify:
        if not alert_id.strip() or evidence is None:
            st.warning("Provide an alert ID and an evidence file.")
            return
        result = request(
            f"/proofs/{alert_id.strip().lower()}/verify",
            method="POST",
            allow_degraded=True,
            data=evidence.getvalue(),
            headers={"Content-Type": "application/octet-stream"},
        )
        st.session_state["last_verification"] = result
    result = st.session_state.get("last_verification")
    if result:
        messages = {
            "VERIFIED": (st.success, "Evidence matches the on-chain digest."),
            "MISMATCH": (st.error, "Evidence does not match the on-chain proof."),
            "PENDING": (st.info, "The proof is pending confirmation."),
            "MISSING": (st.warning, "No proof was found for this alert."),
            "UNAVAILABLE": (st.error, "Live proof verification is unavailable."),
        }
        display, message = messages[result["status"]]
        display(message)
        with st.expander("Verification result"):
            st.json(result)


@st.fragment(run_every="12s")
def audit_page():
    render_page("Blockchain Audit", audit_content)


def simulation_content(_metrics):
    st.caption(
        "Runs submit development transactions to the shared local Anvil deployment."
    )
    recent = request("/simulations", params={"limit": 15})["items"]
    busy = any(run["status"] in {"QUEUED", "RUNNING"} for run in recent)
    with st.form("launch-simulation"):
        scenario = st.selectbox(
            "Scenario", list(SCENARIOS), format_func=SCENARIOS.__getitem__
        )
        start = st.form_submit_button(
            "Launch simulation", type="primary", disabled=busy
        )
    if start:
        run = request("/simulations", method="POST", json={"scenario": scenario})
        st.session_state["selected_run"] = run["run_id"]
        st.rerun(scope="fragment")
    if not recent:
        st.info("Launch a scenario to start tracking its transactions.")
        return

    by_id = {run["run_id"]: run for run in recent}
    selected = st.session_state.get("selected_run")
    choices = list(by_id)
    run_id = st.selectbox(
        "Recent runs",
        choices,
        index=choices.index(selected) if selected in by_id else 0,
        format_func=lambda key: (
            f"{SCENARIOS[by_id[key]['scenario']]} · {time_utc(by_id[key]['created_at'])} · {key[:8]}"
        ),
    )
    run = request(f"/simulations/{run_id}")
    st.subheader("Execution")
    received = run["completed_transactions"]
    planned = run["planned_transactions"]
    st.progress(
        received / planned,
        text=f"{run['status'].title()} · {received} of {planned} receipts",
    )
    st.caption(f"Run {run_id}  ·  Seed {run['seed']}")
    if run["error"]:
        st.error(run["error"])
    if run["results"]:
        scored = sum(item["severity"] is not None for item in run["results"])
        alerts = sum(item["alert_id"] is not None for item in run["results"])
        one, two = st.columns(2)
        one.metric("Scored events", scored, border=True)
        two.metric("Active alerts", alerts, border=True)
        st.dataframe(
            [
                {
                    "Transaction hash": item["tx_hash"],
                    "Operation": OPERATIONS.get(item["operation"], "Indexing"),
                    "Severity": (item["severity"] or "Pending").title(),
                    "Alert": item["alert_id"] or "—",
                }
                for item in run["results"]
            ],
            hide_index=True,
            width="stretch",
        )


@st.fragment(run_every="3s")
def simulation_page():
    render_page("Simulation", simulation_content)


st.set_page_config(
    page_title="DeFi Monitor", page_icon=":material/monitoring:", layout="wide"
)
st.markdown(
    """
<style>
[data-testid="stMainBlockContainer"] {max-width: 1350px; padding-top: 4.25rem;}
[data-testid="stMetric"] {background: #131e2a; border-color: #2b3c50;}
@media (max-width: 620px) {
  [data-testid="stHorizontalBlock"] {flex-wrap: wrap;}
  [data-testid="stColumn"] {min-width: min(100%, 140px);}
  .st-key-overview-charts [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {flex: 1 0 100%;}
}
</style>
""",
    unsafe_allow_html=True,
)
st.sidebar.markdown("### DeFi Monitor")
st.sidebar.caption("Local anomaly monitoring")
navigation = st.navigation(
    [
        st.Page(
            overview, title="Overview", icon=":material/space_dashboard:", default=True
        ),
        st.Page(
            transactions_page,
            title="Transactions",
            icon=":material/swap_horiz:",
            url_path="transactions",
        ),
        st.Page(
            alerts_page,
            title="Fraud Alerts",
            icon=":material/notification_important:",
            url_path="alerts",
        ),
        st.Page(
            audit_page,
            title="Blockchain Audit",
            icon=":material/verified_user:",
            url_path="audit",
        ),
        st.Page(
            simulation_page,
            title="Simulation",
            icon=":material/science:",
            url_path="simulation",
        ),
    ]
)
navigation.run()
