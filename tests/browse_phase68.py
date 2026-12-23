"""Verify that the seven workspaces work as one application. Read-only unless --launch is given.

Every record is followed by clicking, never by building its address in the test, and its identity
is compared with the API. Failures come from responses changed inside the test browser. --launch
submits exactly one payment, one loan and one repayment and writes demo.json. --only runs parts.
"""

import argparse
import asyncio
import hashlib
import json
import re
import time
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from playwright.async_api import async_playwright, expect

from tests.browse_phase62 import settled
from tests.browse_phase64 import api, dusd, fits, shot

PAGES = {
    "/": "Live Overview", "/transaction-lab": "DeFi Transaction Lab",
    "/transaction-network": "Live Transaction Network", "/investigation": "Investigation Center",
    "/blockchain-audit": "Blockchain Audit", "/ml-data-quality": "Machine Learning & Data Quality",
    "/infrastructure": "Infrastructure Monitoring",
}  # fmt: skip
VIEWS = (
    "/investigation?view=alerts", "/blockchain-audit/proofs", "/blockchain-audit/lab", "/ml-data-quality/evaluation",
    "/ml-data-quality/data-quality", "/ml-data-quality/shift", "/ml-data-quality/explainability",
    "/infrastructure/streaming", "/infrastructure/performance", "/infrastructure/deployment",
)  # fmt: skip


def at(page):
    parts = urlsplit(page.url)
    return unquote(parts.path), {key: values[0] for key, values in parse_qs(parts.query).items()}


async def reach(page, path, **query):
    """Wait for a page, then compare its decoded path and parameters."""
    for _ in range(100):
        found, params = at(page)
        if found == path and all(params.get(key) == str(value) for key, value in query.items()):
            return
        await asyncio.sleep(0.1)
    raise AssertionError((page.url, path, query))


def shows(page, value):
    return page.locator(f'button[aria-label$="{value}"]').first


async def click(page, name, within=None, exact=True):
    await (within or page).get_by_role("link", name=name, exact=exact).first.click(timeout=15000)


async def heading(page, title):
    await expect(page.get_by_role("heading", level=1, name=title)).to_be_visible(timeout=15000)


async def example(page, base, query="severity=CRITICAL&operation=LOAN_ISSUED"):
    """The newest event of a kind with a Lab run and an explanation. Newer events have none yet."""
    for item in (await api(page, base, f"investigation/events?limit=50&{query}"))["items"]:
        if item["run_id"] and (await api(page, base, f"ml/explanations/{quote(item['event_id'])}"))["state"] == "AVAILABLE":
            return item
    raise AssertionError(f"No explained event with a run: {query}")


async def settle(page):
    await page.wait_for_load_state("networkidle")
    await page.evaluate("document.fonts.ready")
    await asyncio.sleep(0.6)


async def routes(page, base, folder):
    for path, title in PAGES.items():
        await page.goto(base + path)
        await heading(page, title)
        assert await page.title() == f"{title} · DeFi Sentinel"
        active = page.locator('.desktop-sidebar .nav-item[aria-current="page"]')
        await expect(active).to_have_count(1)
        await expect(active).to_have_text(title)
    for path in VIEWS:
        await page.goto(base + path)
        await heading(page, next(title for home, title in PAGES.items() if home != "/" and path.startswith(home)))
        await expect(page.locator('.desktop-sidebar .nav-item[aria-current="page"]')).to_have_count(1)
    for path in ("/unknown", "/investigation/not-an-event", "/blockchain-audit/proofs/0x12", "/ml-data-quality/none"):
        await page.goto(base + path)
        await expect(page.get_by_text(re.compile("unavailable|does not (exist|contain)"))).to_be_visible(timeout=15000)
    # The menu reaches every workspace and starts each one at its top.
    await page.goto(base)
    for path, title in list(PAGES.items())[1:] + [("/", "Live Overview")]:
        await page.evaluate("scrollTo(0, document.body.scrollHeight)")
        await page.locator(".desktop-sidebar").get_by_role("link", name=title, exact=True).click()
        await heading(page, title)
        assert at(page)[0] == path and await page.evaluate("scrollY") == 0, path
        assert await page.evaluate("document.activeElement.id") == "main-content"


async def overview(page, base, folder):
    transactions, alerts, proofs = [await api(page, base, path) for path in (
        "transactions?scope=canonical&limit=6", "alerts?status=active&limit=6", "proofs?scope=canonical&status=CONFIRMED&limit=4")]  # fmt: skip
    await page.goto(base)
    region = page.get_by_role("region", name="Recent transaction table").get_by_role("row")
    await expect(region.nth(1)).to_be_visible(timeout=15000)
    for item in transactions["items"][:3]:
        row = page.locator("tr", has=page.locator(f'button[aria-label="Copy transaction hash {item["tx_hash"]}"]'))
        await click(page, "Investigate", row)
        await reach(page, f"/investigation/{item['event_id']}", revision=item["revision"])
        await expect(shows(page, item["tx_hash"])).to_be_visible(timeout=15000)
        await click(page, "Back to Live Overview")
    rows = page.locator(".alert-list li")
    await expect(rows.first).to_be_visible()
    for index, item in enumerate(alerts["items"][:3]):
        await click(page, "Investigate", rows.nth(index))
        await reach(page, f"/investigation/{item['event_id']}", revision=item["revision"], section="audit")
        await expect(shows(page, item["alert_id"])).to_be_visible(timeout=15000)
        await click(page, "Back to Live Overview")
    item = proofs["items"][0]
    row = page.locator("tr", has=page.locator(f'button[aria-label="Copy anchoring transaction hash {item["anchor_tx_hash"]}"]'))
    await click(page, "Open proof", row)
    await reach(page, f"/blockchain-audit/proofs/{item['alert_id']}")
    await click(page, "Back to Live Overview")
    for name, path, query in (
        ("Canonical transactions", "/investigation", {}), ("Predictions", "/ml-data-quality/shift", {}),
        ("Active alerts", "/investigation", {"view": "alerts"}), ("Confirmed anchors", "/blockchain-audit/proofs", {}),
        ("All transactions", "/investigation", {}), ("All alerts", "/investigation", {"view": "alerts"}),
        ("All proofs", "/blockchain-audit/proofs", {}), ("Kafka lag", "/infrastructure/streaming", {}),
        ("PostgreSQL", "/infrastructure", {"focus": "postgres"}), ("Apache Kafka", "/infrastructure", {"focus": "kafka"}),
        ("Anvil RPC", "/infrastructure", {"focus": "anvil"}), ("Monitoring API", "/infrastructure", {"focus": "api"}),
        ("Simulation runner", "/infrastructure", {"focus": "simulation-runner"}), ("Open infrastructure monitoring", "/infrastructure", {}),
    ):  # fmt: skip
        await click(page, name)
        await reach(page, path, **query)
        if "focus" in query:
            await expect(page.locator(f'.infra-inspector[data-selected="{query["focus"]}"]')).to_be_visible(timeout=15000)
        await click(page, "Back to Live Overview")
        await heading(page, "Live Overview")


async def journey(page, base, folder):
    """Follow one critical loan through every workspace, then all the way back."""
    event = await example(page, base)
    tx, alert, run = event["tx_hash"], event["alert_id"], event["run_id"]
    path = f"/investigation/{event['event_id']}"
    await page.goto(f"{base}/transaction-network?operation={event['operation']}&severity=CRITICAL")
    await page.get_by_text("Transaction list").click()
    await page.locator(f'tr[data-event="{event["event_id"]}"] .net-link').click()
    panel = page.get_by_role("complementary", name="Investigation panel")
    for value in (tx, alert, event["event_id"]):
        await expect(shows(panel, value)).to_be_visible()
    start = page.url

    await click(page, "Investigate transaction", panel)
    await reach(page, path, revision=event["revision"])
    await expect(page.get_by_role("heading", level=1)).to_have_text(f"{dusd(event['amount_raw'])} DUSD")
    await click(page, "Inputs and contributions")
    await reach(page, path, section="features")
    await expect(page.locator("[data-raw]")).to_be_visible(timeout=15000)
    raw = await page.locator("[data-raw]").get_attribute("data-raw")
    await click(page, "Compare with the model-wide importance")
    await reach(page, "/ml-data-quality/explainability", event=event["event_id"])
    linked = page.locator("section:has(#ml-individual)")
    await expect(linked.locator(f'[data-raw="{raw}"]')).to_be_visible(timeout=15000)
    await expect(linked.get_by_role("link", name="Open this event in the Investigation Center")).to_have_attribute(
        "href", re.compile(re.escape(quote(event["event_id"], safe=""))))
    await click(page, "Back to the investigation")
    await page.get_by_role("button", name="Alert and proof").click()
    await expect(shows(page, alert)).to_be_visible()
    await click(page, "Verify evidence in Blockchain Audit")
    await reach(page, f"/blockchain-audit/proofs/{alert}")
    proof = await api(page, base, f"audit/proofs/{alert}")
    original, anchor = page.locator("section:has(#aud-event)"), page.locator("section:has(#aud-anchor)")
    await expect(original).to_contain_text(tx)
    await expect(anchor).to_contain_text(proof["proof"]["anchor_tx_hash"])
    await expect(anchor).not_to_contain_text(tx)
    await expect(anchor).to_contain_text("moves no DUSD")
    await click(page, "Try to tamper with a copy")
    await reach(page, "/blockchain-audit/lab", alert=alert)
    await expect(page.locator("#aud-copy")).to_be_visible(timeout=15000)

    # Each page returns to the one before it, down to the filtered graph.
    await click(page, "Back to the proof")
    await reach(page, f"/blockchain-audit/proofs/{alert}")
    await click(page, "Back to the investigation")
    await reach(page, path, section="audit")
    await click(page, "Back to the graph")
    await expect(page).to_have_url(start)
    await expect(shows(panel, tx)).to_be_visible(timeout=15000)

    if run:
        await click(page, "Open in the Lab", panel)
        await reach(page, "/transaction-lab", run=run, tx=tx)
        tracker = page.get_by_role("region", name="Execution tracker")
        await expect(shows(tracker.locator(".lab-insight"), tx)).to_be_visible(timeout=15000)
        await click(page, "Show in graph", tracker)
        await reach(page, "/transaction-network", mode="individual", tx=tx, focus=event["event_id"])
        await expect(page.locator("[data-edge]")).to_have_count(1, timeout=15000)
        await click(page, "Back to the Lab")
        await expect(shows(tracker.locator(".lab-insight"), tx)).to_be_visible(timeout=15000)
        await click(page, "Open audit proof", tracker)
        await reach(page, f"/blockchain-audit/proofs/{alert}")


async def lab(page, base, folder):
    """Links from the Lab keep naming their run and step while newer runs arrive."""
    runs = (await api(page, base, "lab/runs?limit=20"))["items"]
    campaign = next(run for run in runs if run["planned_transactions"] > 2 and run["status"] == "SUCCEEDED")
    full = await api(page, base, f"lab/runs/{campaign['run_id']}")
    step = full["steps"][2]
    await page.goto(f"{base}/transaction-lab?run={campaign['run_id']}")
    tracker = page.get_by_role("region", name="Execution tracker")
    await tracker.locator(".lab-step").nth(2).click(timeout=15000)
    await reach(page, "/transaction-lab", run=campaign["run_id"], step=3)

    # A newer run appears in the list. The selected transaction must not change.
    fake = {**runs[0], "run_id": "00000000-0000-4000-8000-000000000001"}

    listed = await page.locator(".lab-run-button").count()

    async def newer(route):
        reply = await route.fetch()
        data = await reply.json()
        await route.fulfill(response=reply, json={**data, "items": [fake, *data["items"]]})

    await page.route(re.compile(r"/api/lab/runs(\?|$)"), newer)
    await expect(page.locator(".lab-run-button")).to_have_count(listed + 1, timeout=15000)
    await expect(shows(tracker.locator(".lab-insight"), step["tx_hash"])).to_be_visible()
    await click(page, "Investigate transaction", tracker)
    await reach(page, f"/investigation/{step['event_id']}", revision=step["revision"])
    await page.get_by_role("button", name="Technical details").click()
    await click(page, "Open in the Lab")
    await reach(page, "/transaction-lab", run=campaign["run_id"], tx=step["tx_hash"])
    await expect(tracker.locator('.lab-step[aria-pressed="true"]')).to_contain_text("3.", timeout=15000)
    await page.unroute(re.compile(r"/api/lab/runs(\?|$)"))

    # Without a run in the address the newest run is shown, and its links still name it.
    await page.goto(f"{base}/transaction-lab")
    newest = await api(page, base, f"lab/runs/{runs[0]['run_id']}")
    if newest["steps"] and newest["steps"][0]["event_id"]:
        await click(page, "Investigate transaction", tracker)
        await click(page, "Back to the Lab")
        await reach(page, "/transaction-lab", run=newest["run_id"], step=1)

    # Wallet links fill the form and submit nothing. The page guard rejects any request but GET.
    wallet = next(item for item in (await api(page, base, "lab/wallets"))["wallets"] if item["id"] == "actor-02")
    await page.goto(f"{base}/transaction-network?wallet={wallet['address']}&focus={wallet['address']}")
    await click(page, "Open in Transaction Lab")
    await expect(page.get_by_label("Signing wallet")).to_have_value(wallet["address"], timeout=15000)
    await expect(page.get_by_label("Amount (DUSD)")).to_have_value("")
    history = page.get_by_role("region", name="Wallet transactions")
    item = (await api(page, base, f"lab/wallets/{wallet['address']}?offset=0"))["transactions"][0]
    await click(page, f"Investigate transaction {item['tx_hash']}", history)
    await reach(page, f"/investigation/{item['event_id']}", revision=item["revision"])
    await click(page, "Back to the Lab")
    await click(page, "Back to the graph")
    await reach(page, "/transaction-network", wallet=wallet["address"], focus=wallet["address"])
    await click(page, "Investigate this wallet’s transactions")
    await reach(page, "/investigation", wallet=wallet["address"])
    expected = await api(page, base, f"investigation/events?limit=25&wallet={wallet['address']}")
    await expect(page.locator(".inv-count")).to_have_text(f"{expected['total']} matching transactions", timeout=15000)
    # Changing a filter keeps the way back.
    await page.get_by_role("button", name="Payment", exact=True).click()
    await reach(page, "/investigation", operation="PAYMENT")
    await click(page, "Back to the graph")
    await reach(page, "/transaction-network", wallet=wallet["address"])


async def graph(page, base, folder):
    """Edge direction and details of one event per operation, against the chain records."""
    platform = (await api(page, base, "network?limit=1"))["contract_address"]
    for operation in ("PAYMENT", "LOAN_ISSUED", "LOAN_REPAID"):
        event = await example(page, base, f"operation={operation}")
        execution = await api(page, base, f"investigation/events/{quote(event['event_id'], safe='')}/execution")
        log = next(item for item in execution["receipt"]["events"] if item["selected"])
        arguments = {item["name"]: str(item["value"]).lower() for item in log["arguments"]}
        money = {"PAYMENT": lambda: (arguments["actor"], arguments["recipient"]), "LOAN_ISSUED": lambda: (platform, arguments["actor"]),
                 "LOAN_REPAID": lambda: (arguments["actor"], platform)}[operation]()  # fmt: skip
        assert (event["source"], event["target"]) == money, (operation, arguments)
        await page.goto(f"{base}/transaction-network?mode=individual&tx={event['tx_hash']}&focus={quote(event['event_id'])}")
        await expect(page.locator(f'[data-edge="{event["event_id"]}"]')).to_have_count(1, timeout=15000)
        panel = page.get_by_role("complementary", name="Investigation panel")
        ends = panel.locator('button[aria-label^="Copy party address"]')
        assert [(await ends.nth(i).get_attribute("title")) for i in range(2)] == list(money)
        for value in (event["amount_raw"], f"{event['block_number']:,}", f"revision {event['revision']}"):
            await expect(panel).to_contain_text(value)


async def explanations(page, base, folder):
    """A linked event is shown even when it is not a recent alert, and a missing explanation says so."""
    coverage = await api(page, base, "ml/coverage")
    old = (await api(page, base, "investigation/events?limit=1&severity=NORMAL&sort=time&direction=asc"))["items"][0]
    await page.goto(f"{base}/ml-data-quality/explainability?event={quote(old['event_id'], safe='')}")
    area = page.locator("section:has(#ml-individual)")
    await expect(area).to_contain_text("Linked event", timeout=15000)
    found = await api(page, base, f"ml/explanations/{quote(old['event_id'], safe='')}")
    await expect(area.locator("[data-raw]")).to_have_attribute("data-raw", str(found["raw_output"]))
    text = page.locator("section:has(#ml-coverage)")
    await expect(text).to_contain_text(f"{coverage['explained']} of {coverage['predictions']}")
    await expect(text).to_contain_text(coverage["generated_at"][:10])
    await expect(area).to_contain_text("Contributions do not add up to the score")
    await page.goto(f"{base}/ml-data-quality/explainability?event=bad")
    await expect(area).to_contain_text("does not contain a valid event", timeout=15000)
    if coverage["not_explained"]:
        newest = (await api(page, base, "investigation/events?limit=1&sort=time"))["items"][0]
        await page.goto(f"{base}/investigation/{quote(newest['event_id'], safe='')}?section=features")
        await expect(page.locator("section:has(#inv-contributions)")).to_contain_text("Explanation unavailable", timeout=15000)
    await page.goto(f"{base}/ml-data-quality/shift")
    await expect(page.get_by_text("Not measurable:")).to_be_visible(timeout=15000)
    await click(page, "Investigate live repayments")
    await reach(page, "/investigation", operation="LOAN_REPAID")


async def integrity(page, base, folder):
    """The complete tampering demonstration, checked against an independent SHA-256."""
    before = await api(page, base, "metrics")
    event = await example(page, base)
    await page.goto(f"{base}/investigation?view=alerts&severity=CRITICAL&tx={event['tx_hash']}")
    await click(page, f"Investigate transaction {event['tx_hash']}")
    await shot(page, folder, "integrity-1-investigation")
    await click(page, "Verify evidence in Blockchain Audit")
    original = await (await page.request.get(f"{base}/api/audit/proofs/{event['alert_id']}/evidence")).body()
    chain = await api(page, base, f"audit/proofs/{event['alert_id']}/chain")
    digest = "0x" + hashlib.sha256(original).hexdigest()
    assert chain["registry"]["digest"] == digest
    registry = page.locator('#aud-evidence >> xpath=ancestor::section >> [data-digest="Read from AuditRegistry"] code')
    await expect(registry).to_have_attribute("aria-label", digest, timeout=20000)
    await page.get_by_role("button", name="Verify original").click()
    await expect(page.locator('[data-status="VERIFIED"]')).to_be_visible(timeout=20000)
    await shot(page, folder, "integrity-2-proof-verified")
    await click(page, "Try to tamper with a copy")
    copy = page.locator("section:has(#aud-copy)")
    await expect(copy.locator("code").first).to_have_attribute("aria-label", digest, timeout=15000)
    await page.get_by_role("button", name="Change one amount digit").click()
    text = await page.locator(".aud-raw textarea").input_value()
    changed = [index for index, pair in enumerate(zip(original.decode(), text, strict=True)) if pair[0] != pair[1]]
    assert len(changed) == 1 and original.decode()[changed[0]].isdigit() and text[changed[0]].isdigit(), changed
    modified = "0x" + hashlib.sha256(text.encode()).hexdigest()
    await expect(copy.locator("code").first).to_have_attribute("aria-label", modified)
    bits = (int(digest, 16) ^ int(modified, 16)).bit_count()
    await expect(page.locator('[data-stat="Differing bits"] dd')).to_have_text(f"{bits} of 256")
    await expect(page.locator(".aud-grid .is-different")).to_have_count(bits)
    await page.get_by_role("button", name="Verify modified copy").click()
    await expect(copy.locator('[data-status="MISMATCH"]')).to_be_visible(timeout=20000)
    await shot(page, folder, "integrity-3-mismatch")
    await page.get_by_role("button", name="Restore original").click()
    await expect(copy.locator('[data-status="NONE"]')).to_be_visible()
    await expect(page.locator('[data-stat="Differing bits"] dd')).to_have_text("0 of 256")
    await page.get_by_role("button", name="Verify modified copy").click()
    await expect(copy.locator('[data-status="VERIFIED"]')).to_be_visible(timeout=20000)
    await shot(page, folder, "integrity-4-restored")
    assert await (await page.request.get(f"{base}/api/audit/proofs/{event['alert_id']}/evidence")).body() == original
    after = await api(page, base, "metrics")
    assert {k: before[k] for k in ("transactions", "alerts", "confirmed_proofs")} == {k: after[k] for k in ("transactions", "alerts", "confirmed_proofs")}
    result = {"alert_id": event["alert_id"], "tx_hash": event["tx_hash"], "bytes": len(original), "digest": digest,
              "changed_position": changed[0], "modified_digest": modified, "differing_bits": bits}  # fmt: skip
    (folder / "integrity.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result), flush=True)


async def states(page, base, folder):
    """Every workspace reports an unreachable API, shows no totals, and recovers by itself."""
    broken = True

    async def answer(route):
        if broken:
            await route.fulfill(status=503, content_type="application/json", body='{"detail":"Temporarily unavailable"}')
        else:
            await route.continue_()

    await page.route("**/api/**", answer)
    for path, title in PAGES.items():
        broken = True
        await page.goto(base + path)
        await heading(page, title)
        await expect(page.locator('[role="alert"], .resource-error').first).to_be_visible(timeout=15000)
        text = await page.locator("main").inner_text()
        assert not re.search(r"\bHealthy\b|\bLive\n|\b0 (canonical|matching|payments)", text.replace("Healthy\nDegraded", "")), (path, text[:600])
        broken = False
        await expect(page.locator('main [role="alert"], main .resource-error')).to_have_count(0, timeout=70000)
    # Loading is announced while a request is open.
    await page.unroute("**/api/**")
    release = asyncio.Event()

    async def wait(route):
        await release.wait()
        await route.continue_()

    await page.route("**/api/**", wait)
    for path in PAGES:
        release.clear()
        await page.goto(base + path)
        await expect(page.locator('[role="status"][aria-label^="Loading"], [aria-label="Loading"]').first).to_be_visible(timeout=15000)
        release.set()
        await expect(page.locator('main [aria-label^="Loading"]')).to_have_count(0, timeout=20000)
    # An empty result is not an error.
    await page.unroute("**/api/**")
    for path in ("/investigation?tx=0xffffffffffff", "/transaction-network?tx=0xffffffffffff", "/blockchain-audit/proofs?tx=0xffffffffffff"):
        await page.goto(base + path)
        await expect(page.get_by_text(re.compile("No (records|events|proofs) match these filters"))).to_be_visible(timeout=15000)


async def keyboard(page, base, folder):
    """The skip link, a visible focus ring and names on every control."""
    for path in PAGES:
        await page.goto(base + path)
        await settle(page)
        await page.keyboard.press("Tab")
        await expect(page.locator(".skip-link")).to_be_focused()
        await page.keyboard.press("Enter")
        await page.keyboard.press("Tab")
        ring = await page.evaluate("(e => [e.tagName, getComputedStyle(e).outlineStyle, parseFloat(getComputedStyle(e).outlineWidth)])(document.activeElement)")
        assert ring[1] != "none" and ring[2] >= 1, (path, ring)
        unnamed = await page.evaluate("""() => [...document.querySelectorAll('button, a[href], input, select, textarea')].filter(e => e.offsetParent)
          .filter(e => !(e.getAttribute('aria-label') || e.textContent.trim() || e.labels?.length || e.title)).map(e => e.outerHTML.slice(0, 120))""")
        assert not unnamed, (path, unnamed)


async def mobile(page, base, folder):
    event = await example(page, base)
    detail = f"/investigation/{quote(event['event_id'], safe='')}"
    extra = [f"{detail}{section}" for section in ("", "?section=features", "?section=history", "?section=audit", "?section=technical")]
    extra += [f"/blockchain-audit/proofs/{event['alert_id']}", f"/blockchain-audit/lab?alert={event['alert_id']}",
              f"/transaction-network?focus={quote(event['event_id'])}", f"/transaction-lab?run={event['run_id']}"]  # fmt: skip
    clipped = []
    for width in (390, 320, 768):
        await page.set_viewport_size({"width": width, "height": 844})
        for path in (*PAGES, *VIEWS, *extra):
            await page.goto(base + path)
            await expect(page.get_by_role("heading", level=1)).to_be_visible(timeout=15000)
            await page.wait_for_load_state("networkidle")
            await fits(page, f"{path} at {width}")
            # A control outside the screen can be reached only inside its own scrolling area.
            outside = await page.evaluate("""width => [...document.querySelectorAll('main button, main a, main select, main input')].filter(e => {
              const box = e.getBoundingClientRect();
              if (!box.width || (box.left >= -1 && box.right <= width + 1)) return false;
              for (let p = e.parentElement; p; p = p.parentElement) if (/auto|scroll/.test(getComputedStyle(p).overflowX) || p.tagName === 'svg') return false;
              return true; }).map(e => e.outerHTML.slice(0, 140))""", width)
            clipped += [(path, width, item) for item in outside[:3]]
    assert not clipped, clipped
    await page.set_viewport_size({"width": 390, "height": 844})
    await page.goto(base)
    for path, title in list(PAGES.items())[1:]:
        await page.get_by_role("button", name="Open navigation").click()
        drawer = page.get_by_role("dialog", name="DeFi Sentinel navigation")
        await drawer.get_by_role("link", name=title, exact=True).click()
        await heading(page, title)
        await expect(drawer).to_be_hidden()


async def screens(page, base, folder):
    event = await example(page, base)
    detail = f"/investigation/{quote(event['event_id'], safe='')}?revision={event['revision']}"
    views = {
        "1-overview": "/", "2-lab": f"/transaction-lab?run={event['run_id']}&tx={event['tx_hash']}" if event["run_id"] else "/transaction-lab",
        "3-network": "/transaction-network", "3-network-event": f"/transaction-network?focus={quote(event['event_id'])}",
        "4-investigation": "/investigation", "4-investigation-event": detail, "4-investigation-inputs": f"{detail}&section=features",
        "4-investigation-proof": f"{detail}&section=audit", "5-audit": "/blockchain-audit", "5-audit-proof": f"/blockchain-audit/proofs/{event['alert_id']}",
        "6-ml": "/ml-data-quality", "6-ml-evaluation": "/ml-data-quality/evaluation", "6-ml-shift": "/ml-data-quality/shift",
        "6-ml-explainability": f"/ml-data-quality/explainability?event={quote(event['event_id'], safe='')}", "7-infrastructure": "/infrastructure",
        "7-infrastructure-streaming": "/infrastructure/streaming", "7-infrastructure-worker": "/infrastructure?focus=ml-worker",
    }  # fmt: skip
    for device, width, height in (("desktop", 1440, 900), ("mobile", 390, 844)):
        await page.set_viewport_size({"width": width, "height": height})
        for name, path in views.items():
            await page.goto(base + path)
            await settle(page)
            await shot(page, folder, f"{device}-{name}")


async def demonstration(page, base, folder):
    """Submit one payment, one loan and one repayment, and follow each by clicking only."""
    await page.goto(base)
    before = await api(page, base, "metrics")
    wallets = (await api(page, base, "lab/wallets"))["wallets"]
    names = {item["id"]: item["address"] for item in wallets}
    recipient = next(item["address"] for item in wallets if item["role"] == "recipient")
    runs, followed = [], []
    for operation, amount in (("PAYMENT", "12.5"), ("LOAN_ISSUED", "60"), ("LOAN_REPAID", "20")):
        await page.locator(".desktop-sidebar").get_by_role("link", name="DeFi Transaction Lab", exact=True).click()
        manual = page.get_by_role("region", name="Manual operation")
        await manual.get_by_label("Operation").select_option(operation, timeout=15000)
        await manual.get_by_label("Signing wallet").select_option(names["actor-02"])
        if operation == "PAYMENT":
            await manual.get_by_label("Recipient").select_option(recipient)
        if operation == "LOAN_REPAID":
            await manual.get_by_label("Active loan").select_option(runs[-1]["steps"][0]["loan_id"], timeout=15000)
        await manual.get_by_label("Amount (DUSD)").fill(amount)
        submit = manual.get_by_role("button", name="Submit operation")
        await expect(submit).to_be_enabled(timeout=20000)
        await asyncio.sleep(2)  # The API accepts one new job every two seconds.
        async with page.expect_response(lambda r: r.url.endswith("/api/lab/runs") and r.request.method == "POST") as sent:
            await submit.click()
        response = await sent.value
        assert response.status == 202, await response.text()
        run = await settled(page.request, base, (await response.json())["run_id"])
        assert run["status"] == "SUCCEEDED" and len(run["steps"]) == 1, run
        runs.append(run)
        # Kept after every operation, so a later failure cannot lose a submitted hash.
        (folder / "demo.json").write_text(json.dumps({"runs": runs}, indent=1) + "\n")
        step = run["steps"][0]
        tx, event = step["tx_hash"], step["event_id"]
        print(operation, tx, step["prediction"], flush=True)

        name = operation.lower().replace("_", "-")
        tracker = page.get_by_role("region", name="Execution tracker")
        insight = tracker.locator(".lab-insight")
        await expect(shows(insight, tx)).to_be_visible(timeout=15000)
        await expect(insight.locator(".lab-score")).to_contain_text(step["prediction"]["severity"].title(), timeout=15000)
        await shot(page, folder, f"demo-{name}-1-lab")
        await click(page, "Show in graph", tracker)
        await reach(page, "/transaction-network", tx=tx, focus=event)
        await expect(page.locator(f'[data-edge="{event}"]')).to_have_count(1, timeout=15000)
        await settle(page)
        await shot(page, folder, f"demo-{name}-2-network")
        await click(page, "Investigate transaction")
        await reach(page, f"/investigation/{event}", revision=step["revision"])
        await expect(shows(page, tx)).to_be_visible(timeout=15000)
        await shot(page, folder, f"demo-{name}-3-investigation")
        await click(page, "Inputs and contributions")
        await expect(page.locator("section:has(#inv-contributions)")).to_contain_text("Explanation unavailable", timeout=15000)
        await shot(page, folder, f"demo-{name}-4-inputs")
        if step["proof"]:
            await page.get_by_role("button", name="Alert and proof").click()
            await click(page, "Verify evidence in Blockchain Audit")
            await reach(page, f"/blockchain-audit/proofs/{step['alert']['alert_id']}")
            await expect(page.locator("section:has(#aud-event)")).to_contain_text(tx, timeout=15000)
            await page.get_by_role("button", name="Verify original").click()
            await expect(page.locator('[data-status="VERIFIED"]')).to_be_visible(timeout=20000)
            await shot(page, folder, f"demo-{name}-5-proof")
        followed.append(operation)
    after = await api(page, base, "metrics")
    assert after["transactions"] == before["transactions"] + 3 and len(followed) == 3


PARTS = (routes, overview, journey, lab, graph, explanations, integrity, states, keyboard, mobile, screens)


async def main(base, folder, only, launch):
    folder.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        for part in (demonstration,) if launch else PARTS:
            if only and part.__name__ not in only and not launch:
                continue
            context = await browser.new_context(viewport={"width": 1440, "height": 900}, has_touch=part is mobile)
            await context.add_init_script(
                "addEventListener('securitypolicyviolation', e => console.error('CSP', e.violatedDirective, e.blockedURI))")
            page = await context.new_page()
            errors, writes = [], []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("console", lambda message: errors.append(message.text) if message.type == "error"
                    and not (part is states and "503" in message.text) else None)
            page.on("request", lambda request: writes.append(urlsplit(request.url).path) if request.method != "GET" else None)
            started = time.monotonic()
            await part(page, base, folder)
            # A verification sends bytes to be hashed. Only the demonstration may submit an operation.
            allowed = {"/api/lab/runs"} if launch else set()
            other = [path for path in writes if path not in allowed and not path.endswith("/verify")]
            assert not errors and not other and writes.count("/api/lab/runs") == (3 if launch else 0), (errors, writes)
            await context.close()
            print(f"{part.__name__}: passed in {time.monotonic() - started:.0f} s", flush=True)
        await browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:3000")
    parser.add_argument("--screenshots", type=Path, default=Path("data/frontend/phase6.8"))
    parser.add_argument("--only", nargs="+", choices=[part.__name__ for part in PARTS])
    parser.add_argument("--launch", action="store_true", help="Submit three real local transactions")
    args = parser.parse_args()
    asyncio.run(main(args.url.rstrip("/"), args.screenshots, args.only, args.launch))
