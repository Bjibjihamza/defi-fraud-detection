"""Verify the Investigation Center in Chromium. Read-only: it submits no transaction.

Pending, historical, empty and failure states come from responses changed inside the test
browser. The recorded data is never modified.
"""

import argparse
import asyncio
import copy
import json
import re
import time
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from playwright.async_api import async_playwright, expect

LIST = re.compile(r"/api/investigation/events\?")
DETAIL = re.compile(r"/api/investigation/events/[^/?]+(\?|$)")
EXECUTION = re.compile(r"/execution(\?|$)")


def dusd(raw, decimals=18):
    whole, part = divmod(int(raw), 10**decimals)
    text = f"{part:0{decimals}d}".rstrip("0")
    return f"{whole:,}" + (f".{text}" if text else "")


async def api(page, base, path):
    response = await page.request.get(f"{base}/api/{path}")
    assert response.ok, (path, response.status)
    return await response.json()


async def records(page, base, query=""):
    return await api(page, base, f"investigation/events?{query}")


async def table_ids(page):
    return await page.locator("[data-event]").evaluate_all(
        "rows => rows.map(row => row.dataset.event)"
    )


async def shows(page, data):
    """The visible table must be exactly this server page."""
    await expect(page.get_by_role("status").first).to_contain_text(
        f"{data['total']} matching"
    )
    for _ in range(40):
        if await table_ids(page) == [r["event_id"] for r in data["items"]]:
            return
        await asyncio.sleep(0.1)
    raise AssertionError((await table_ids(page))[:3])


async def shot(page, folder, name, full=True):
    await page.evaluate("scrollTo(0, 0); document.activeElement?.blur()")
    await asyncio.sleep(0.3)
    await page.screenshot(path=folder / f"{name}.png", full_page=full)


async def fits(page, name):
    width = page.viewport_size["width"]
    actual = await page.evaluate("document.documentElement.scrollWidth")
    assert actual <= width, (name, actual, width)


def link(event, section=None):
    path = f"/investigation/{quote(event['event_id'], safe='')}?revision={event['revision']}"
    return path + (f"&section={section}" if section else "")


async def explorer(page, base, folder):
    started = time.perf_counter()
    await page.goto(f"{base}/investigation")
    await expect(page.locator("[data-event]").first).to_be_visible(timeout=15000)
    first_ms = round((time.perf_counter() - started) * 1000)
    metrics = await api(page, base, "metrics")
    risks = metrics["severities"]
    for label, value in {
        "Canonical transactions": metrics["transactions"],
        "Normal": risks["NORMAL"],
        "Elevated": risks["ELEVATED"],
        "Critical": risks["CRITICAL"],
        "Awaiting prediction": metrics["transactions"] - sum(risks.values()),
        "Critical alerts with confirmed proof": (
            f"{metrics['confirmed_proofs']} of {risks['CRITICAL']}"
        ),
    }.items():
        await expect(page.locator(f'[data-stat="{label}"] dd')).to_have_text(str(value))
    data = await records(page, base, "limit=25")
    await shows(page, data)
    row = page.locator("[data-event]").first
    item = data["items"][0]
    for text in (
        dusd(item["amount_raw"], data["token_decimals"]),
        data["labels"][item["source"]],
        data["labels"][item["target"]],
    ):
        await expect(row).to_contain_text(text)
    await shot(page, folder, "desktop-transactions")

    # Paging and sorting happen on the server.
    await page.get_by_role("button", name="Next", exact=True).click()
    await shows(page, await records(page, base, "limit=25&offset=25"))
    await expect(page).to_have_url(re.compile(r"page=2"))
    await page.go_back()
    await shows(page, data)
    header = page.get_by_role("columnheader")
    for column, key in (("DUSD", "amount"), ("Risk score", "score"), ("Operation", "operation")):
        for way in ("desc", "asc"):
            await header.filter(has_text=column).get_by_role("button").click()
            await shows(
                page, await records(page, base, f"limit=25&sort={key}&direction={way}")
            )

    # Combined filters, held in the URL and kept after a reload.
    await page.goto(f"{base}/investigation")
    filters = page.get_by_role("region", name="Investigation filters")
    await filters.get_by_label("Wallet or label").fill("actor-01")
    await filters.get_by_role("button", name="Loan repaid").click()
    await filters.get_by_role("button", name="Critical").click()
    await filters.get_by_label("Min DUSD").fill("20")
    await filters.get_by_label("Min score").fill("99.5")
    await filters.get_by_label("Audit status").select_option("CONFIRMED")
    query = (
        "limit=25&wallet=actor-01&operation=LOAN_REPAID&severity=CRITICAL"
        "&min_amount=20&min_score=99.5&audit_status=CONFIRMED"
    )
    found = await records(page, base, query)
    assert 0 < found["total"] < metrics["transactions"]
    await shows(page, found)
    await page.reload()
    await shows(page, found)
    await shot(page, folder, "desktop-filters")
    filtered = page.url

    # Opening an event and coming back keeps every filter.
    await page.locator("[data-event]").first.get_by_role("link").click()
    await expect(page.get_by_role("heading", level=1)).to_contain_text("DUSD")
    await page.get_by_role("link", name="Back to results").click()
    assert page.url == filtered
    await shows(page, found)
    await filters.get_by_label("Max score").fill("400")
    await expect(filters.get_by_text("Use a score from 0 to 100.")).to_be_visible()
    await shows(page, found)
    await filters.get_by_role("button", name="Clear filters").click()
    await expect(filters.get_by_label("Max score")).to_have_value("")
    await shows(page, data)

    # Changes made before the page renders again must not undo each other.
    for _ in range(5):
        await filters.get_by_role("button", name="Critical").click()
        await expect(filters.get_by_role("button", name="Clear filters")).to_be_enabled()
        await page.evaluate(
            "() => { const find = (text) => [...document.querySelectorAll('.net-filters button')]"
            ".find((item) => item.textContent.trim().startsWith(text));"
            " find('Clear filters').click(); find('Payment').click(); }"
        )
        await expect(page).to_have_url(re.compile(r"\?operation=PAYMENT$"))
        await filters.get_by_role("button", name="Clear filters").click()
    await shows(page, data)

    # Scores just below a threshold must not be rounded up to it.
    for low, high in ((94.9, 94.9999), (98.9, 98.9999)):
        near = await records(page, base, f"limit=25&min_score={low}&max_score={high}")
        await page.goto(f"{base}/investigation?minscore={low}&maxscore={high}")
        await shows(page, near)
        for text in await page.locator(".inv-score").all_inner_texts():
            assert float(text) == low, text
    await page.goto(f"{base}/investigation")
    await shows(page, data)

    hashed = data["items"][3]["tx_hash"]
    await filters.get_by_label("Transaction hash").fill(hashed)
    await shows(page, await records(page, base, f"limit=25&tx_hash={hashed}"))
    await filters.get_by_role("button", name="Clear filters").click()
    run = next(r["run_id"] for r in data["items"] if r["run_id"])
    await filters.get_by_label("Lab or dashboard run").select_option(run)
    await shows(page, await records(page, base, f"limit=25&run_id={run}"))
    await filters.get_by_role("button", name="Clear filters").click()
    await filters.get_by_label("Revisions").select_option("historical")
    await expect(page.get_by_text("No records match these filters.")).to_be_visible()

    # Alerts have their own order and link to the alert section.
    await page.goto(f"{base}/investigation?view=alerts")
    alerts = await records(page, base, "limit=25&alerts_only=true&sort=detected")
    assert alerts["total"] == metrics["alerts"]
    await shows(page, alerts)
    await expect(page.get_by_text("They are not confirmed fraud.")).to_be_visible()
    await header.filter(has_text="Risk score").get_by_role("button").click()
    await shows(page, await records(page, base, "limit=25&alerts_only=true&sort=score"))
    await shot(page, folder, "desktop-alerts")
    alert = alerts["items"][0]
    await page.goto(f"{base}/investigation/alerts/{alert['alert_id']}")
    await expect(page.get_by_role("heading", name="Alert", exact=True)).to_be_visible()
    assert unquote(urlsplit(page.url).path).endswith(alert["event_id"])
    return first_ms


async def inspect(page, base, folder, event, name):
    """Every section of one event against the API, and the API value of every input."""
    detail = await api(page, base, f"investigation/events/{event['event_id']}")
    started = time.perf_counter()
    await page.goto(base + link(event))
    await expect(page.get_by_role("heading", level=1)).to_have_text(
        f"{dusd(event['amount_raw'])} DUSD"
    )
    elapsed = round((time.perf_counter() - started) * 1000)
    await expect(page.locator(".inv-header")).to_contain_text("Executed successfully")
    await expect(page.locator(".inv-header")).to_contain_text(
        event["severity"].capitalize()
    )
    await expect(page.get_by_text("not a probability of fraud")).to_be_visible()
    for stage, value in detail["stages"].items():
        line = page.locator(f'[data-stage="{stage}"]')
        if value["at"]:
            shown = await line.locator("time").first.get_attribute("datetime")
            assert shown == value["at"], stage
        else:
            await expect(line.locator("time")).to_have_count(0)
    await shot(page, folder, f"{name}-overview")

    tabs = page.get_by_role("group", name="Investigation sections")
    await tabs.get_by_role("button", name="Model inputs").click()
    await expect(page.locator("[data-feature]")).to_have_count(11)
    shown = await page.locator("[data-feature]").evaluate_all(
        "items => Object.fromEntries("
        "items.map(i => [i.dataset.feature, JSON.parse(i.dataset.value)]))"
    )
    assert shown == detail["prediction"]["features"]
    missing = sum(value is None for value in shown.values())
    await expect(page.locator(".inv-value.is-missing")).to_have_count(missing)
    await shot(page, folder, f"{name}-features")

    await tabs.get_by_role("button", name="Wallet history").click()
    await expect(page.locator("section:has(#inv-history)")).to_be_visible()
    if detail["history"]["total"]:
        await expect(page.locator("section:has(#inv-recent)")).to_contain_text(
            f"of {detail['history']['total']}"
        )
    await shot(page, folder, f"{name}-history")

    await tabs.get_by_role("button", name="Alert and proof").click()
    proof = page.locator("section:has(#inv-proof)")
    if event["severity"] == "CRITICAL":
        await expect(proof).to_contain_text("Same digest on chain")
        await expect(proof).to_contain_text("does not show that the prediction is correct")
    else:
        await expect(proof).to_contain_text("Only critical alerts are anchored.")
    await shot(page, folder, f"{name}-audit")

    await tabs.get_by_role("button", name="Technical details").click()
    transaction = detail["transaction"]
    for value in (transaction["event_id"], transaction["block_hash"], transaction["amount_raw"]):
        await expect(page.locator("section:has(#inv-identity)")).to_contain_text(value)
    await expect(page.locator(".inv-log.is-selected")).to_have_count(1)
    await shot(page, folder, f"{name}-technical")
    await page.go_back()
    await expect(page.locator("section:has(#inv-proof)")).to_be_visible()
    return elapsed


async def states(page, base, folder, event):
    """States absent from the live history, simulated only inside this browser."""
    original = await api(page, base, f"investigation/events/{event['event_id']}")

    async def serve(value):
        await page.unroute(DETAIL)
        await page.route(DETAIL, lambda route: route.fulfill(json=value))
        await page.goto(base + link(event))

    pending = copy.deepcopy(original)
    pending |= {"prediction": None, "calibration": None, "alert_id": None, "proof": None}
    for stage in ("prediction", "alert", "proof"):
        pending["stages"][stage] = {"state": "PENDING", "at": None}
    await serve(pending)
    await expect(page.get_by_text("This is not a normal result.")).to_be_visible()
    await expect(page.locator(".inv-header")).not_to_contain_text("Normal")
    await expect(page.locator('[data-stage="prediction"]')).to_contain_text("Pending")
    await shot(page, folder, "state-pending")

    historical = copy.deepcopy(original)
    historical["transaction"]["canonical"] = False
    historical["history"] = None
    historical["revisions"] = [
        {"revision": 1, "canonical": True, "block_hash": "0x" + "1" * 64,
         "orphaned_at": None, "viewable": True},
        {"revision": 0, "canonical": False, "viewable": True,
         "block_hash": original["transaction"]["block_hash"],
         "orphaned_at": "2026-12-22T22:00:00Z"},
    ]
    await serve(historical)
    await expect(page.locator(".inv-header")).to_contain_text("Historical")
    await expect(page.get_by_role("link", name="Show in graph")).to_have_count(0)
    await page.get_by_role("button", name="Technical details").click()
    await expect(page.get_by_role("link", name="Revision 1")).to_be_visible()
    await page.get_by_role("button", name="Wallet history").click()
    await expect(page.get_by_text("Not available for a historical revision.")).to_be_visible()
    await page.unroute(DETAIL)

    async def fail(route):
        await route.fulfill(status=503, json={"detail": "Unavailable"})

    # An unreachable chain hides only what the chain provides.
    await page.route(EXECUTION, fail)
    await page.goto(base + link(event))
    await expect(page.locator(".inv-header")).to_contain_text("Receipt unavailable")
    await expect(page.get_by_text("not a probability of fraud")).to_be_visible()
    await page.unroute(EXECUTION)

    await page.route(DETAIL, fail)
    await page.goto(base + link(event))
    await expect(page.get_by_role("alert")).to_be_visible()
    await page.unroute(DETAIL)
    await page.goto(f"{base}/investigation/31337%3A0x{'0' * 64}%3A1")
    await expect(page.get_by_role("alert")).to_be_visible()
    await page.goto(f"{base}/investigation/not-an-event")
    await expect(page.get_by_text("does not contain a valid event")).to_be_visible()
    await page.goto(f"{base}/investigation/alerts/0x{'0' * 64}")
    await expect(page.get_by_text("This alert was not found.")).to_be_visible()

    release = asyncio.Event()

    async def hold(route):
        await release.wait()
        await route.continue_()

    await page.route(LIST, hold)
    await page.goto(f"{base}/investigation")
    await expect(page.get_by_label("Loading records")).to_be_attached()
    release.set()
    await expect(page.locator("[data-event]").first).to_be_visible()
    await page.unroute(LIST)
    # A failure after data has arrived keeps the table and says it is old.
    await page.route(LIST, fail)
    await expect(page.get_by_role("alert")).to_contain_text(
        "shows the last data received", timeout=14000
    )
    await expect(page.locator("[data-event]").first).to_be_visible()
    await page.unroute(LIST)
    await page.route(LIST, fail)
    await page.goto(f"{base}/investigation")
    await expect(page.get_by_role("alert")).to_be_visible()
    await expect(page.locator("[data-event]")).to_have_count(0)
    await page.unroute(LIST)


async def navigation(page, base, event):
    """Entry from each module and return to it with its state."""
    heading = page.get_by_role("heading", level=1)
    await page.goto(base)
    await page.get_by_role("link", name="Investigate", exact=True).first.click()
    await expect(heading).to_contain_text("DUSD")
    await page.get_by_role("link", name="Back to Live Overview").click()
    await expect(page.get_by_role("heading", name="Live Overview")).to_be_visible()

    graph = (
        f"/transaction-network?mode=individual&operation={event['operation']}"
        f"&focus={quote(event['event_id'], safe='')}"
    )
    await page.goto(base + graph)
    panel = page.get_by_role("complementary", name="Investigation panel")
    await panel.get_by_role("link", name="Investigate transaction").click()
    await expect(heading).to_have_text(f"{dusd(event['amount_raw'])} DUSD")
    await page.get_by_role("link", name="Back to the graph").click()
    await expect(page).to_have_url(re.compile(f"operation={event['operation']}"))
    await expect(panel.get_by_role("link", name="Investigate transaction")).to_be_visible()

    await page.goto(base + link(event))
    await page.get_by_role("link", name="Show in graph").click()
    await expect(page.locator("[data-edge]")).to_have_count(1)
    await expect(panel.get_by_role("link", name="Investigate transaction")).to_be_visible()
    await page.go_back()
    await page.get_by_role("link", name="Wallet in graph").click()
    await expect(panel.get_by_role("link", name="Investigate this wallet")).to_be_visible()
    await panel.get_by_role("link", name="Investigate this wallet").click()
    await expect(page).to_have_url(re.compile(r"/investigation\?wallet=0x"))
    await expect(page.locator("[data-event]").first).to_be_visible()

    run = next(
        r for r in (await api(page, base, "lab/runs"))["items"] if r["status"] == "SUCCEEDED"
    )
    await page.goto(f"{base}/transaction-lab?run={run['run_id']}")
    await page.get_by_role("link", name="Investigate transaction").click()
    await expect(heading).to_contain_text("DUSD")
    await page.get_by_role("link", name="Back to the Lab").click()
    await expect(page).to_have_url(re.compile(run["run_id"]))


async def mobile(page, base, folder, events):
    await page.goto(f"{base}/investigation")
    await expect(page.locator("[data-event]").first).to_be_visible(timeout=15000)
    await fits(page, "transactions")
    await shot(page, folder, "mobile-transactions", full=False)
    await page.locator("[data-event]").first.scroll_into_view_if_needed()
    await page.screenshot(path=folder / "mobile-records.png")
    await page.get_by_label("Sort by").select_option("score")
    await shows(page, await records(page, base, "limit=25&sort=score"))
    await page.goto(f"{base}/investigation?view=alerts")
    await expect(page.locator("[data-event]").first).to_be_visible()
    await fits(page, "alerts")
    for section in ("overview", "features", "history", "audit", "technical"):
        await page.goto(base + link(events["CRITICAL"], section))
        await expect(page.locator(".inv-header")).to_contain_text("Executed")
        await fits(page, section)
        await shot(page, folder, f"mobile-{section}")


async def run(base, folder, parts):
    folder.mkdir(parents=True, exist_ok=True)
    report = {"status": "ok", "parts": parts}
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        context = await browser.new_context(viewport={"width": 1440, "height": 1000})
        page = await context.new_page()
        errors, hosts, writes = [], set(), []
        for target in (context,):
            target.on("request", lambda r: hosts.add(urlsplit(r.url).netloc))
            target.on(
                "request", lambda r: writes.append(r.url) if r.method != "GET" else None
            )
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on(
            "console",
            lambda m: errors.append(m.text)
            if m.type == "error" and "Failed to load resource" not in m.text
            else None,
        )
        events = {}
        for severity in ("NORMAL", "ELEVATED", "CRITICAL"):
            # The newest event of each severity. Repayments are flagged by a known shift,
            # so prefer another operation where one exists.
            query = f"limit=1&severity={severity}"
            found = await records(
                page, base, f"{query}&operation=PAYMENT&operation=LOAN_ISSUED"
            )
            if not found["items"]:
                found = await records(page, base, query)
            events[severity] = found["items"][0]
        everything = (await records(page, base, "limit=100&direction=asc"))["items"]
        if "explorer" in parts:
            report["first_table_ms"] = await explorer(page, base, folder)
        if "details" in parts:
            report["detail_ms"] = {
                name: await inspect(page, base, folder, event, name.lower())
                for name, event in events.items()
            }
            first = everything[0]  # No history: average, ratio and elapsed time are missing.
            await inspect(page, base, folder, first, "missing-history")
            late = None
            offset = 0
            while late is None:
                batch = await records(page, base, f"limit=100&offset={offset}")
                for item in batch["items"]:
                    detail = await api(page, base, f"investigation/events/{item['event_id']}")
                    if detail["context"]["missing"]:
                        late = item
                        break
                offset += 100
                if offset >= batch["total"]:
                    break
            if late:
                await inspect(page, base, folder, late, "missing-context")
                await page.goto(base + link(late))
                await expect(page.locator('[data-stage="correlated"]')).to_contain_text(
                    "One arrived later"
                )
            report["missing_context_event"] = bool(late)
        if "navigation" in parts:
            await navigation(page, base, events["CRITICAL"])
        assert not errors, errors
        if "states" in parts:
            await states(page, base, folder, events["CRITICAL"])
            assert not errors, errors
        if "mobile" in parts:
            phone = await browser.new_context(
                viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True
            )
            small = await phone.new_page()
            small.on("pageerror", lambda error: errors.append(str(error)))
            await mobile(small, base, folder, events)
            assert not errors, errors
        assert hosts <= {urlsplit(base).netloc}, hosts
        assert not writes, writes
        await browser.close()
    print(json.dumps(report, indent=2))


PARTS = ("explorer", "details", "navigation", "states", "mobile")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:3000")
    parser.add_argument("--output", type=Path, default=Path("data/frontend/phase6.4"))
    parser.add_argument("--only", choices=PARTS, action="append")
    options = parser.parse_args()
    asyncio.run(run(options.base, options.output, options.only or list(PARTS)))
