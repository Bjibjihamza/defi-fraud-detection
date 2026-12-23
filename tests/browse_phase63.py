"""Verify the Live Transaction Network in Chromium.

The default run is read-only. Failure, empty, pending and retraction states come from
intercepted responses inside the test browser. --launch submits three small operations.
"""

import argparse
import asyncio
import copy
import json
import math
import re
import time
from collections import Counter
from pathlib import Path
from uuid import uuid4

from playwright.async_api import async_playwright, expect

API = re.compile(r"/api/network(\?|$)")


def amount(raw):
    whole, part = divmod(int(raw), 10**18)
    decimals = f"{part:018d}".rstrip("0")
    return f"{whole:,}" + (f".{decimals}" if decimals else "")


async def snapshot(page, base, query=""):
    return await (await page.request.get(f"{base}/api/network?{query}")).json()


async def consistent(page, data):
    """Statistics, drawn edges and the list must describe the same events."""
    events = data["events"]
    total = sum(int(event["amount_raw"]) for event in events)
    risks = Counter(event["severity"] or "PENDING" for event in events)
    for label, value in {
        "Operations": f"{len(events)} of {data['total_events']}",
        "Volume": f"{amount(total)} DUSD",
        "Elevated": str(risks["ELEVATED"]),
        "Critical": str(risks["CRITICAL"]),
        "Awaiting score": str(risks["PENDING"]),
    }.items():
        await expect(page.locator(f'[data-stat="{label}"] dd')).to_have_text(value)
    await expect(page.locator("[data-edge]")).to_have_count(len(events))
    drawn = await page.locator("[data-edge]").evaluate_all(
        "items => items.map(item => item.dataset.edge)"
    )
    assert set(drawn) == {event["event_id"] for event in events}


async def positions(page):
    return await page.locator("[data-node]").evaluate_all(
        "items => Object.fromEntries("
        "items.map(i => [i.dataset.node, i.getAttribute('transform')]))"
    )


async def zoom_state(page):
    return await page.locator(".net-viewport").get_attribute("transform")


async def refresh(page):
    async with page.expect_response(API):
        await page.get_by_role("button", name="Refresh", exact=True).click()
    await asyncio.sleep(0.2)


async def shot(page, folder, name, full=False):
    await page.evaluate("scrollTo(0, 0); document.activeElement?.blur()")
    await asyncio.sleep(0.4)
    await page.screenshot(path=folder / f"{name}.png", full_page=full)


async def desktop(page, base, folder):
    timings = {}
    started = time.perf_counter()
    await page.goto(f"{base}/transaction-network")
    await expect(page.locator("[data-node]").first).to_be_visible(timeout=15000)
    modes = page.get_by_role("group", name="Graph mode")
    await expect(
        modes.get_by_role("button", name="Aggregated relationships")
    ).to_have_attribute("aria-pressed", "true")
    timings["first_graph_ms"] = round((time.perf_counter() - started) * 1000)
    data = await snapshot(page, base)
    await shot(page, folder, "desktop-aggregated")
    await expect(page.locator(".net-coverage")).to_contain_text(
        f"all {len(data['events'])} matching operations are loaded (limit 500)"
    )
    held = await positions(page), await zoom_state(page)
    for name in ("Individual transactions", "Aggregated relationships") * 2:
        await modes.get_by_role("button", name=name).click()
        await asyncio.sleep(0.3)
        assert (await positions(page), await zoom_state(page)) == held, "mode moved nodes"
    await modes.get_by_role("button", name="Individual transactions").click()
    await consistent(page, data)
    await shot(page, folder, "desktop-network")

    # Navigation controls, wheel zoom, background pan and node dragging.
    fitted = await zoom_state(page)
    for name in ("Zoom in", "Zoom out"):
        before = await zoom_state(page)
        await page.get_by_role("button", name=name).click()
        await asyncio.sleep(0.4)
        assert await zoom_state(page) != before, name
    canvas = page.locator(".net-canvas > svg")
    await canvas.scroll_into_view_if_needed()
    box = await canvas.bounding_box()
    corner = (box["x"] + 12, box["y"] + 12)
    await page.mouse.move(*corner)
    before = await zoom_state(page)
    await page.mouse.wheel(0, -240)
    await asyncio.sleep(0.2)
    assert await zoom_state(page) != before, "wheel zoom"
    before = await zoom_state(page)
    await page.mouse.down()
    await page.mouse.move(corner[0] + 60, corner[1] + 40, steps=4)
    await page.mouse.up()
    assert await zoom_state(page) != before, "pan"
    await page.get_by_role("button", name="Fit to view").click()
    await asyncio.sleep(0.5)
    assert await zoom_state(page) == fitted, "fit to view"

    actor = next(e for e in data["entities"] if e["label"] == "actor-01")["address"]
    node = page.locator(f'[data-node="{actor}"]')
    place = await node.locator(".net-shape").bounding_box()
    before = (await positions(page))[actor]
    middle = (place["x"] + place["width"] / 2, place["y"] + place["height"] / 2)
    await page.mouse.move(*middle)
    await page.mouse.down()
    await page.mouse.move(middle[0] + 45, middle[1] + 30, steps=6)
    await page.mouse.up()
    assert (await positions(page))[actor] != before, "drag"
    # A busy machine draws fewer frames, so wait for rest instead of a fixed time.
    previous, deadline = None, time.monotonic() + 40
    while (current := await positions(page)) != previous:
        assert time.monotonic() < deadline, "the layout never came to rest"
        previous = current
        await asyncio.sleep(1)

    # Selecting and refreshing keep positions, a custom zoom and the selection.
    await page.get_by_role("button", name="Zoom in").click()
    await asyncio.sleep(0.4)
    custom = await zoom_state(page)
    await node.press("Enter")
    panel = page.get_by_role("complementary", name="Investigation panel")
    await expect(panel.get_by_role("heading", name="actor-01")).to_be_visible()
    held = await positions(page), await zoom_state(page)
    assert held[1] == custom, "selection changed the zoom"
    samples = []
    for _ in range(3):
        began = time.perf_counter()
        await refresh(page)
        samples.append(round((time.perf_counter() - began) * 1000) - 200)
    timings["manual_refresh_ms"] = samples
    assert (await positions(page), await zoom_state(page)) == held, "layout moved"
    await expect(panel.get_by_role("heading", name="actor-01")).to_be_visible()

    # Wallet panel against the API.
    own = [e for e in data["events"] if actor in (e["source"], e["target"])]
    outgoing = [e for e in own if e["source"] == actor]
    text = amount(sum(int(e["amount_raw"]) for e in outgoing))
    await expect(panel).to_contain_text(f"{len(outgoing)} · {text} DUSD")
    wallets = await (await page.request.get(f"{base}/api/lab/wallets")).json()
    live = next(w for w in wallets["wallets"] if w["address"] == actor)
    await expect(panel).to_contain_text(f"{amount(live['token_balance_raw'])} DUSD")
    assert await page.locator("[data-edge].is-dim").count() == len(
        data["events"]
    ) - len(own)
    await page.get_by_role("button", name="Fit to view").click()
    await asyncio.sleep(0.5)
    await shot(page, folder, "desktop-wallet")
    await expect(panel.get_by_role("link", name="Open in Transaction Lab")).to_have_attribute(
        "href", f"/transaction-lab?wallet={actor}"
    )

    # A drawn edge opens the matching transaction.
    event = next(e for e in data["events"] if e["proof_status"] == "CONFIRMED")
    edge = page.locator(f'[data-edge="{event["event_id"]}"]')
    await edge.locator(".net-hit").dispatch_event("click")
    await expect(edge).to_have_class(re.compile("is-selected"))
    for value in (
        event["amount_raw"],
        event["model_version"],
        f"{math.floor(event['risk_score'] * 10 + 1e-9) / 10:.1f}",
        f"{event['block_number']}",
        "confirmed",
    ):
        await expect(panel).to_contain_text(value)
    for label, value in (
        ("transaction hash", event["tx_hash"]),
        ("event identifier", event["event_id"]),
        ("anchor transaction hash", event["anchor_tx_hash"]),
    ):
        await panel.get_by_role("button", name=f"Copy {label}").click()
        assert await page.evaluate("navigator.clipboard.readText()") == value, label
    await shot(page, folder, "desktop-transaction")

    # Aggregated mode against an independent grouping.
    await page.get_by_role("button", name="Aggregated relationships").click()
    groups = {}
    for item in data["events"]:
        key = f"{item['source']}>{item['target']}>{item['operation']}"
        groups.setdefault(key, []).append(item)
    await expect(page.locator("[data-edge]")).to_have_count(len(groups))
    pairs = {tuple(key.split(">")[:2]) for key in groups}
    assert any((b, a) in pairs for a, b in pairs), "no bidirectional pair to test"
    order = ("CRITICAL", "ELEVATED", "NORMAL", None)
    for key, members in groups.items():
        await page.locator(f'[data-edge="{key}"] .net-hit').dispatch_event("click")
        total = sum(int(item["amount_raw"]) for item in members)
        await expect(panel.locator(".net-amount")).to_have_text(f"{amount(total)} DUSD")
        await expect(panel.locator("dl > div").nth(2)).to_have_text(
            f"Transactions{len(members)}"
        )
        severity = next(s for s in order if s in {m["severity"] for m in members})
        await expect(page.locator(f'[data-edge="{key}"]')).to_have_class(
            re.compile(f"risk-{severity or 'PENDING'}")
        )
        await expect(panel.locator(".net-events li")).to_have_count(min(50, len(members)))
    await panel.locator(".net-events button").first.click()
    await expect(panel.get_by_text("Raw amount")).to_be_visible()
    await page.get_by_role("button", name="Individual transactions").click()

    # Expanded workspace.
    await page.get_by_role("button", name="Expand workspace").click()
    size = await page.locator(".net-workspace").bounding_box()
    assert (size["width"], size["height"]) == (1440, 1000), size
    await page.keyboard.press("Escape")
    await expect(page.locator(".net-workspace.is-expanded")).to_have_count(0)
    return timings, data


async def filters(page, base, data):
    await page.goto(f"{base}/transaction-network?mode=individual")
    await expect(page.locator("[data-node]").first).to_be_visible()
    bar = page.get_by_role("region", name="Network filters")
    clear = bar.get_by_role("button", name=re.compile("Clear filters"))
    sample = data["events"][len(data["events"]) // 2]

    async def check(query):
        await consistent(page, await snapshot(page, base, query))

    async def choose(name):
        await bar.get_by_role("button", name=name, exact=True).click()

    await choose("Payment")
    await check("operation=PAYMENT")
    await choose("Elevated")
    await check("operation=PAYMENT&severity=ELEVATED")
    await bar.get_by_label("Min DUSD").fill("10.5")
    await check("operation=PAYMENT&severity=ELEVATED&min_amount=10.5")
    await page.reload()  # Filters live in the URL.
    await check("operation=PAYMENT&severity=ELEVATED&min_amount=10.5")
    await clear.click()
    await check("")
    for label, value, query in (
        ("Wallet or label", "actor-02", "wallet=actor-02"),
        ("Wallet or label", sample["source"], f"wallet={sample['source']}"),
        ("Transaction hash", sample["tx_hash"], f"tx_hash={sample['tx_hash']}"),
        ("Transaction hash", sample["tx_hash"][:12], f"tx_hash={sample['tx_hash'][:12]}"),
        ("Max DUSD", "20", "max_amount=20"),
    ):
        await bar.get_by_label(label).fill(value)
        await check(query)
        await clear.click()
        await check("")
    for value, seconds in (("15m", 900), ("1h", 3600), ("24h", 86400), ("7d", 604800)):
        await bar.get_by_label("Time range").select_option(value)
        await check(f"window_seconds={seconds}")
        note = bar.locator(".net-time-note")
        await expect(note).to_contain_text("not from the current time")
        await expect(note).to_contain_text(data["latest_event_at"][11:16])
        await expect(note).to_contain_text("This view starts at")
    await clear.click()
    run = data["runs"][0]["run_id"]
    await bar.get_by_label("Lab or dashboard run").select_option(run)
    await check(f"run_id={run}")
    await clear.click()
    await bar.get_by_label("Transaction hash").fill("nonsense")
    await expect(bar.get_by_role("alert")).to_contain_text("Start with 0x")
    await bar.get_by_label("Transaction hash").fill("0x" + "0" * 64)
    await expect(page.get_by_text("No events match these filters.")).to_be_visible()
    await clear.click()
    await check("")
    await page.locator(".net-list summary").click()
    rows = page.locator(".net-list tbody tr")
    await expect(rows).to_have_count(min(50, len(data["events"])))
    while await page.get_by_role("button", name="Show 50 more").count():
        await page.get_by_role("button", name="Show 50 more").click()
    await expect(rows).to_have_count(len(data["events"]))


async def states(context, base, data):
    """Isolated states. Intercepted responses never leave this browser page."""
    page = await context.new_page()
    served = copy.deepcopy(data)
    mode = {"fail": False, "calls": 0, "active": 0, "overlap": 0}

    async def handle(route):
        mode["calls"] += 1
        mode["active"] += 1
        mode["overlap"] = max(mode["overlap"], mode["active"])
        await asyncio.sleep(0.05)
        mode["active"] -= 1
        if mode["fail"]:
            await route.fulfill(status=503, json={"detail": "Data unavailable"})
        else:
            await route.fulfill(json=served)

    await page.route(API, handle)
    mode["fail"] = True
    await page.goto(f"{base}/transaction-network?mode=individual")
    await expect(page.get_by_role("alert")).to_be_visible()
    await expect(page.locator("[data-node]")).to_have_count(0)
    mode["fail"] = False

    full = served["events"]
    served["events"] = []
    served["matched_events"] = served["total_events"] = 0
    await refresh(page)
    await expect(page.get_by_text("No canonical transactions have been collected")).to_be_visible()

    newest, rest = full[0], full[1:]
    pending = newest | dict.fromkeys(
        ("severity", "risk_score", "model_version", "scored_at", "alert_id",
         "proof_status", "anchor_tx_hash", "anchor_block", "confirmed_at")
    )
    pending["prediction_status"] = "PENDING"
    served["events"], served["total_events"] = rest, len(rest)
    served["matched_events"] = len(rest)
    await refresh(page)
    before = await positions(page)
    served["events"], served["total_events"] = [pending, *rest], len(full)
    await refresh(page)
    edge = page.locator(f'[data-edge="{newest["event_id"]}"]')
    await expect(edge).to_have_class(re.compile("risk-PENDING.*is-new"))
    await expect(page.locator("[data-edge].is-new")).to_have_count(1)
    after = await positions(page)
    assert all(after[key] == value for key, value in before.items()), "nodes moved"
    await edge.locator(".net-hit").dispatch_event("click")
    panel = page.get_by_role("complementary", name="Investigation panel")
    await expect(panel).to_contain_text("Awaiting a prediction")

    served["events"] = [newest, *rest]
    await refresh(page)
    await expect(edge).to_have_class(re.compile(f"risk-{newest['severity']}"))
    await expect(panel).to_contain_text(newest["model_version"])
    await expect(page.locator(".net-activity")).to_contain_text("1 newly scored")
    await expect(page.locator("[data-edge]")).to_have_count(len(full))

    # An outage keeps the graph. A duplicate row never draws a second edge.
    mode["fail"] = True
    await refresh(page)
    await expect(page.locator(".page-intro .badge")).to_have_text("Stale")
    await expect(page.locator("[data-edge]")).to_have_count(len(full))
    mode["fail"] = False
    served["events"] = [newest, newest, *rest]
    await refresh(page)
    await expect(page.locator(".page-intro .badge")).to_have_text("Live")
    await expect(page.locator("[data-edge]")).to_have_count(len(full))

    served["events"] = rest
    await refresh(page)
    await expect(edge).to_have_count(0)
    await expect(panel).to_contain_text("no longer lists this event as canonical")

    # Limits: 500 loaded of 742 matches, 300 of them drawn individually.
    served["events"] = [
        newest | {"event_id": f"31337:0x{index:064x}:1"} for index in range(500)
    ]
    served |= {"matched_events": 742, "total_events": 742, "truncated": True}
    await refresh(page)
    coverage = page.locator(".net-coverage.is-partial")
    await expect(coverage).to_contain_text("newest 500 of 742 matching operations")
    await expect(coverage).to_contain_text("exclude 242 older ones")
    await expect(coverage).to_contain_text("draws the newest 300 and hides 200")
    await expect(page.locator("[data-edge]")).to_have_count(300)

    # The open panel also looks up the missing event, so close it before counting.
    await page.get_by_role("button", name="Pause").click()
    await panel.get_by_role("button", name="Close details").click()
    calls = mode["calls"]
    await asyncio.sleep(6)
    assert mode["calls"] == calls, "polled while paused"
    await page.get_by_role("button", name="Resume").click()
    await asyncio.sleep(6)
    assert mode["calls"] >= calls + 2, "did not resume"
    await page.get_by_role("link", name="Live Overview").first.click()
    await expect(page.get_by_role("heading", name="Live Overview", exact=True)).to_be_visible()
    calls = mode["calls"]
    await asyncio.sleep(6)
    assert mode["calls"] == calls, "polled after leaving the page"
    await page.close()


async def mobile(browser, base, folder):
    context = await browser.new_context(
        viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True
    )
    page = await context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    await page.goto(f"{base}/transaction-network")
    await expect(page.locator("[data-node]").first).to_be_visible(timeout=15000)
    await shot(page, folder, "mobile-network", full=True)
    # Node labels must be readable on screen, inside the graph and clear of each other.
    boxes = await page.locator(".net-label").evaluate_all(
        "items => items.map(i => { const b = i.getBoundingClientRect();"
        " return [b.left, b.top, b.right, b.bottom, parseFloat(getComputedStyle(i).fontSize)"
        " * i.getScreenCTM().a]; })"
    )
    canvas = await page.locator(".net-canvas").bounding_box()
    for index, (left, top, right, bottom, size) in enumerate(boxes):
        assert size >= 10, f"label is {size:.1f} px"
        assert left >= canvas["x"] and right <= canvas["x"] + canvas["width"], "clipped"
        for other in boxes[index + 1 :]:
            apart = (
                right <= other[0] or other[2] <= left or bottom <= other[1] or other[3] <= top
            )
            assert apart, "labels overlap"
    await page.locator("[data-node]").first.tap()
    panel = page.get_by_role("complementary", name="Investigation panel")
    await expect(panel).to_contain_text("Current on-chain state")
    await page.locator(".net-list summary").click()
    width = await page.evaluate("document.documentElement.scrollWidth")
    assert width <= 390, f"overflow: {width}"
    graph = await page.locator(".net-stage").bounding_box()
    side = await panel.bounding_box()
    assert side["y"] >= graph["y"] + graph["height"], "panel is not stacked"
    await page.locator(".net-list summary").click()
    await shot(page, folder, "mobile-wallet", full=True)
    assert not errors, errors
    await context.close()


async def launch(page, base):
    """Three small real operations: payment through the UI, loan and part repayment."""
    data = await snapshot(page, base)
    known = {event["event_id"] for event in data["events"]}
    wallet = next(e["address"] for e in data["entities"] if e["label"] == "actor-01")
    recipient = next(
        e["address"] for e in data["entities"] if e["label"] == "recipient-01"
    )
    lab = await page.context.new_page()
    results = []
    await page.goto(f"{base}/transaction-network?mode=individual")
    await expect(page.locator("[data-edge]")).to_have_count(len(known))

    async def follow(run_id, name):
        """Timestamps are observed by this test, so they include its 50 ms sampling."""
        seen, deadline = {}, time.monotonic() + 60
        run = {}
        while time.monotonic() < deadline:
            now = time.monotonic()
            if "mined" not in seen or "settled" not in seen:
                run = await (await page.request.get(f"{base}/api/lab/runs/{run_id}")).json()
                assert run["status"] != "FAILED", run
                step = run["steps"][0] if run["steps"] else {}
                if step.get("event_id"):
                    seen.setdefault("canonical", now)
                    if step["prediction"] and step["stages"]["proof"]["state"] in (
                        "COMPLETE", "NOT_APPLICABLE",
                    ):
                        seen.setdefault("settled", now)
                if step.get("tx_hash"):
                    seen.setdefault("mined", now)
            if step.get("event_id"):
                edge = page.locator(f'[data-edge="{step["event_id"]}"]')
                if await edge.count():
                    seen.setdefault("drawn", now)
                    if "risk-PENDING" not in await edge.get_attribute("class"):
                        seen.setdefault("scored", now)
            if {"settled", "scored"} <= seen.keys():
                break
            await asyncio.sleep(0.05)
        assert {"settled", "scored"} <= seen.keys(), (seen, run)
        await refresh(page)
        event = next(
            e
            for e in (await snapshot(page, base))["events"]
            if e["event_id"] == step["event_id"]
        )
        results.append(
            {
                "operation": name,
                **{
                    key: event[key]
                    for key in (
                        "tx_hash", "event_id", "source", "target", "amount_raw",
                        "severity", "risk_score", "proof_status", "anchor_tx_hash",
                    )
                },
                "canonical_to_drawn_s": round(seen["drawn"] - seen["canonical"], 2),
                "canonical_to_scored_edge_s": round(seen["scored"] - seen["canonical"], 2),
            }
        )
        return step

    # Links from the network prefill the form but never submit it.
    await lab.goto(f"{base}/transaction-lab?wallet={wallet}")
    form = lab.get_by_role("region", name="Manual operation")
    await expect(form.get_by_label("Signing wallet")).to_have_value(wallet)
    await form.get_by_role("combobox", name="Recipient").select_option(recipient)
    await form.get_by_label("Amount (DUSD)").fill("3.25")
    async with lab.expect_response(
        lambda r: r.url.endswith("/api/lab/runs") and r.request.method == "POST"
    ) as posted:
        await form.get_by_role("button", name="Submit operation").click()
    await follow((await (await posted.value).json())["run_id"], "PAYMENT")
    await lab.close()

    async def submit(**request):
        await asyncio.sleep(2.5)
        response = await page.request.post(
            f"{base}/api/lab/runs",
            data={"kind": "manual", "actor": wallet, **request},
            headers={"Idempotency-Key": str(uuid4()), "Origin": base},
        )
        assert response.status == 202, await response.text()
        return await follow((await response.json())["run_id"], request["operation"])

    loan = await submit(operation="LOAN_ISSUED", amount="12.5")
    await submit(operation="LOAN_REPAID", amount="12.5", loan_id=loan["loan_id"])

    final = await snapshot(page, base)
    added = {e["event_id"] for e in final["events"]} - known
    assert added == {result["event_id"] for result in results}, added
    platform = final["contract_address"]
    assert [(r["source"], r["target"]) for r in results] == [
        (wallet, recipient), (platform, wallet), (wallet, platform),
    ]
    await consistent(page, final)
    return results


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:3000")
    parser.add_argument("--output", type=Path, default=Path("data/frontend/phase6.3"))
    parser.add_argument("--launch", action="store_true")
    options = parser.parse_args()
    base, folder = options.url.rstrip("/"), options.output
    folder.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        context = await browser.new_context(viewport={"width": 1440, "height": 1000})
        await context.grant_permissions(["clipboard-read", "clipboard-write"], origin=base)
        page = await context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on(
            "console",
            lambda m: errors.append(m.text) if m.type == "error" else None,
        )
        if options.launch:
            report = {"operations": await launch(page, base)}
            name = "live-operations.json"
        else:
            timings, data = await desktop(page, base, folder)
            print("desktop ok", flush=True)
            await asyncio.gather(
                filters(page, base, data), states(context, base, data)
            )
            print("filters and states ok", flush=True)
            await mobile(browser, base, folder)
            report = {"status": "ok", "events": len(data["events"]), **timings}
            name = "browser-report.json"
        assert not errors, errors
        await browser.close()
    (folder / name).write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
