"""Verify the Infrastructure Monitoring workspace in Chromium. Read-only.

Shown values are compared with the API, which tests/verify_phase67.py and reconcile_phase67.py
compare with every source. Failures, stale data and new activity come from responses changed
inside the test browser. No service is stopped. --only runs one part, so that parts can run
side by side.
"""

import argparse
import asyncio
import json
import re
import time
from pathlib import Path

from playwright.async_api import async_playwright, expect

from tests.browse_phase64 import api, fits, shot

HOME = "/infrastructure"
GRAPH = "[aria-label='Infrastructure graph']"


def number(value):
    return f"{value:,}"


async def open_page(page, base, path=""):
    await page.goto(base + HOME + path)
    await expect(page.locator("[data-updated]")).to_be_visible(timeout=20000)


async def ready(page, base, query=""):
    await open_page(page, base, query)
    await expect(page.locator("[data-node]")).to_have_count(20)


def node(page, name):
    return page.locator(f'[data-node="{name}"]')


async def positions(page):
    return await page.locator("[data-node]").evaluate_all(
        "all => Object.fromEntries(all.map(n => [n.dataset.node, n.getAttribute('transform')]))"
    )


async def view(page):
    return await page.locator(f"{GRAPH} > g").get_attribute("transform")


async def fact(page, name):
    return await page.locator(f'.infra-inspector [data-fact="{name}"] dd').first.inner_text()


async def topology(page, base, folder):
    await ready(page, base)
    data, status = await api(page, base, "infrastructure/topology"), await api(page, base, "infrastructure/status")
    drawn = await page.locator("[data-edge]").evaluate_all("all => all.map(e => e.dataset.edge)")
    assert sorted(drawn) == sorted(edge["id"] for edge in data["edges"])
    for item in data["nodes"]:
        shown = node(page, item["id"])
        await expect(shown).to_have_class(re.compile("is-service" if item["service"] else "is-logical"))
        if item["service"]:
            await expect(shown).to_have_attribute("data-state", status["services"][item["id"]]["state"])
        else:
            assert await shown.get_attribute("data-state") is None
            assert "logical part, not a container" in await shown.get_attribute("aria-label")
    await expect(page.locator(".infra-summary")).to_contain_text("12 services")
    # Every label stays inside its own card.
    outside = await page.locator("[data-node]").evaluate_all("""all => all.filter(n => {
      const card = n.querySelector('rect').getBoundingClientRect();
      return [...n.querySelectorAll('text')].some(t => { const b = t.getBoundingClientRect(); return b.left < card.left || b.right > card.right || b.bottom > card.bottom; });
    }).map(n => n.dataset.node)""")
    assert not outside, outside
    stage = await page.locator(".infra-canvas").bounding_box()
    assert stage["width"] > 1000 and stage["height"] > 550, stage
    await fits(page, "topology")
    await shot(page, folder, "topology")


async def inspection(page, base, folder):
    await ready(page, base)
    status = await api(page, base, "infrastructure/status")
    database, chain = status["database"], status["chain"]
    stage = {item["id"]: item for item in status["stages"]}
    expected = {
        "anvil": {"Chain ID": "31337", "Latest block": number(chain["latest_block"]), "Client": chain["client_version"],
                  "Collector": number(database["checkpoint"]["scanned_block"])},
        "kafka": {"Brokers": "1", "Pipeline topics": "4", "Consumer groups": "phase5-audit-v1: lag 0"},
        "transactions.onchain": {"End offset": number(status["kafka"]["topics"][0]["partitions"][0]["end_offset"]), "phase3-enricher-v1": "lag 0"},
        "postgres": {"Events": number(database["records"]["transactions"]), "Audit proofs": number(database["records"]["audit_proofs"]), "Outbox waiting": "0"},
        "collector": {"Events collected": number(stage["collection"]["count"]), "Output": "transactions.onchain"},
        "session-producer": {"Sessions published": number(database["records"]["sessions"])},
        "enricher": {"Events enriched": number(stage["features"]["count"]), "Consumer lag": "0 offsets"},
        "ml-worker": {"Model": "random_forest-v2-2d1e66f40d4c", "Thresholds": "Elevated 95, critical 99", "Awaiting prediction": "0", "Explanations": "of", "Model inference": "samples"},
        "audit-worker": {"Critical alerts": number(database["severities"]["CRITICAL"]), "Confirmed anchors": number(database["proofs"]["CONFIRMED"]), "Failed or conflicting": "0 failed, 0 conflicting",
                         "Alert to confirmed proof": "samples", "Gas per anchor": "Median"},
        "evidence-files": {"Recorded files": number(stage["evidence"]["count"])},
        "simulation-runner": {"Finished": f"{database['jobs']['SUCCEEDED']} succeeded"},
        "api": {"postgres": "Answered in", "kafka": "Answered in", "anvil": "Answered in"},
        "sentinel": {"Local address": "127.0.0.1:3000", "Observed through": "HTTP health page"},
        "dashboard": {"Local address": "127.0.0.1:8501"},
        "DeFiPlatform": {"On the chain": "Confirmed by RPC"},
        "AuditRegistry": {"Confirmed anchors": number(stage["anchoring"]["count"])},
        "session-files": {},
    }  # fmt: skip
    names = {"anvil": "blockchain", "kafka": "kafka", "ml-worker": "ml", "audit-worker": "audit"}
    for name, facts in expected.items():
        # A click on the title, because the center of a container can hold a topic or contract.
        await node(page, name).click(position={"x": 60, "y": 14})
        panel = page.locator(f'.infra-inspector[data-selected="{name}"]')
        await expect(panel).to_be_visible()
        await expect(page).to_have_url(re.compile(f"focus={re.escape(name)}"))
        for title, value in facts.items():
            await expect(panel.locator(f'[data-fact="{title}"] dd').first).to_contain_text(value, timeout=8000)
        if name in status["services"]:
            for title in ("State", "Observed through", "Checked", "Last healthy", "Image", "Docker check"):
                assert await fact(page, title), (name, title)
            await expect(panel.locator('[data-fact="Docker check"]')).to_contain_text("not visible to the API")
            worker = name not in ("anvil", "kafka", "postgres", "api", "sentinel", "dashboard")
            await expect(panel.get_by_text("not that the worker is completely healthy")).to_have_count(int(worker))
        if name in names:
            await shot(page, folder, f"selected-{names[name]}")
    await page.get_by_role("button", name="Clear selection").click()
    await expect(page.get_by_text("Select a component or a connection")).to_be_visible()
    await expect(page.locator(".infra-canvas .is-dim")).to_have_count(0)


async def interactions(page, base, folder):
    await ready(page, base)
    start = await positions(page)
    dim = page.locator(".infra-canvas .infra-node.is-dim")

    # Connection selection, with the keyboard too.
    edge = page.locator('[data-edge="audit-worker>AuditRegistry"]')
    await edge.focus()
    await page.keyboard.press("Enter")
    panel = page.locator(".infra-inspector")
    await expect(panel).to_contain_text("Blockchain write")
    await expect(panel).to_contain_text("not traffic at this moment")
    await expect(page.locator(".infra-edge.is-related")).to_have_count(1)
    await expect(page.locator(".infra-edge-label.is-shown")).to_have_count(1)
    line = page.locator('[data-edge="collector>postgres"] .infra-hit')
    box = await line.bounding_box()
    await page.mouse.click(box["x"] + box["width"] / 2, box["y"] + 20)
    await expect(panel).to_contain_text("Database access")

    # Upstream and downstream follow the data only.
    await node(page, "ml-worker").click()
    await page.get_by_role("button", name="Downstream", exact=True).click()
    await expect(dim).to_have_count(12)
    lit = "all => all.filter(n => !n.classList.contains('is-dim')).map(n => n.dataset.node).sort()"
    found = await page.locator("[data-node]").evaluate_all(lit)
    assert found == sorted(["AuditRegistry", "alerts.critical", "anvil", "api", "audit-worker", "evidence-files", "kafka", "ml-worker"]), found
    await page.get_by_role("button", name="Upstream", exact=True).click()
    await expect(node(page, "enricher")).not_to_have_class(re.compile("is-dim"))
    found = await page.locator("[data-node]").evaluate_all(lit)
    assert {"enricher", "collector", "DeFiPlatform", "simulation-runner", "session-files"} <= set(found) and "audit-worker" not in found, found
    await expect(page).to_have_url(re.compile("focus=ml-worker&trace=upstream"))
    await page.locator(".infra-stage").screenshot(path=folder / "upstream.png")
    await page.reload()
    await expect(page.locator('.infra-inspector[data-selected="ml-worker"]')).to_be_visible(timeout=15000)
    await expect(page.get_by_role("button", name="Upstream", exact=True)).to_have_attribute("aria-pressed", "true")
    await page.get_by_role("button", name="Direct", exact=True).click()

    # Shown labels never cover each other.
    await node(page, "kafka").click(position={"x": 60, "y": 14})
    boxes = await page.locator(".infra-edge-label.is-shown").evaluate_all("all => all.map(t => { const b = t.getBBox(); return [b.x, b.y, b.x + b.width, b.y + b.height]; })")
    assert len(boxes) == 8
    for index, a in enumerate(boxes):
        for b in boxes[:index]:
            assert a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] + 3 or b[3] <= a[1] + 3, (a, b)
    await page.locator(".infra-canvas > svg").click(position={"x": 8, "y": 8})
    await expect(dim).to_have_count(0)

    # Zoom, pan, fit, drag and reset.
    fitted = await view(page)
    await page.get_by_role("button", name="Zoom in").click()
    await asyncio.sleep(0.4)
    zoomed = await view(page)
    assert zoomed != fitted
    canvas = await page.locator(".infra-canvas").bounding_box()
    await page.mouse.move(canvas["x"] + 20, canvas["y"] + 200)
    await page.mouse.down()
    await page.mouse.move(canvas["x"] + 90, canvas["y"] + 240, steps=4)
    await page.mouse.up()
    assert await view(page) != zoomed
    await page.get_by_role("button", name="Fit to view").click()
    await asyncio.sleep(0.5)
    assert await view(page) == fitted
    await page.mouse.move(canvas["x"] + 300, canvas["y"] + 300)
    top = await page.evaluate("scrollY")
    await page.mouse.wheel(0, 150)  # A plain wheel scrolls the page.
    await asyncio.sleep(0.3)
    assert await view(page) == fitted and await page.evaluate("scrollY") > top
    await page.evaluate("scrollTo(0, 0)")
    await page.keyboard.down("Control")
    await page.mouse.wheel(0, -200)
    await page.keyboard.up("Control")
    assert await view(page) != fitted
    await page.get_by_role("button", name="Fit to view").click()
    await asyncio.sleep(0.5)

    path = await page.locator('[data-edge="transactions.enriched>ml-worker"] .infra-line').get_attribute("d")
    box = await node(page, "kafka").bounding_box()
    await page.mouse.move(box["x"] + 60, box["y"] + 14)
    await page.mouse.down()
    await page.mouse.move(box["x"] + 90, box["y"] + 34, steps=5)
    await page.mouse.up()
    moved = await positions(page)
    assert {name for name in start if moved[name] != start[name]} == {"kafka", "transactions.onchain", "transactions.offchain", "transactions.enriched", "alerts.critical"}
    assert await page.locator('[data-edge="transactions.enriched>ml-worker"] .infra-line').get_attribute("d") != path

    # A new answer keeps the moved nodes and the same elements.
    await page.evaluate("document.querySelectorAll('[data-node]').forEach(n => { n.kept = true; })")
    updated = await page.locator("[data-updated]").get_attribute("data-updated")
    await expect(page.locator("[data-updated]")).not_to_have_attribute("data-updated", updated, timeout=12000)
    assert await positions(page) == moved
    assert await page.evaluate("[...document.querySelectorAll('[data-node]')].every(n => n.kept)")
    await page.get_by_role("button", name="Reset layout").click()
    await asyncio.sleep(0.5)
    assert await positions(page) == start

    await page.get_by_role("button", name="Expand graph").click()
    await asyncio.sleep(0.3)
    box = await page.locator(".infra-stage").bounding_box()
    assert (box["x"], box["y"], box["width"], box["height"]) == (0, 0, 1440, 900), box
    await page.screenshot(path=folder / "expanded.png")
    await page.keyboard.press("Escape")
    await expect(page.get_by_role("button", name="Expand graph")).to_be_visible()


async def streaming(page, base, folder):
    await open_page(page, base, "/streaming")
    kafka = (await api(page, base, "infrastructure/status"))["kafka"]
    for topic in kafka["topics"]:
        row = page.locator(f'[data-topic="{topic["name"]}"]')
        for key in ("start", "end"):
            await expect(row.locator(f'[data-offset="{key}"]')).to_have_text(number(topic["partitions"][0][f"{key}_offset"]))
    for group in kafka["groups"]:
        for part in group["partitions"]:
            row = page.locator(f'[data-group="{group["group_id"]}"][data-reads="{part["topic"]}"]')
            await expect(row.locator('[data-offset="committed"]')).to_have_text(number(part["committed_offset"]))
            await expect(row.locator('[data-offset="lag"]')).to_have_text(number(part["lag"]))
    await expect(page.get_by_text("not a count of stored messages")).to_be_visible()
    await fits(page, "streaming")
    await shot(page, folder, "streaming")
    await page.get_by_role("link", name="ml-worker").click()
    await expect(page.locator('.infra-inspector[data-selected="ml-worker"]')).to_be_visible()


async def performance(page, base, folder):
    await open_page(page, base, "/performance")
    status, data = await api(page, base, "infrastructure/status"), await api(page, base, "infrastructure/performance")
    for item in status["stages"]:
        card = page.locator(f'[data-stage="{item["id"]}"]')
        await expect(card.locator("strong")).to_have_text(number(item["count"]))
        await expect(card).to_contain_text("Waiting work not recorded" if item["pending"] is None else f"{item['pending']} waiting")
    for level, count in status["database"]["severities"].items():
        await expect(page.locator(f'[data-branch="{level}"] strong')).to_have_text(number(count))
    await expect(page.locator('[data-branch="ELEVATED"]')).to_contain_text("Prediction and alert")
    for item in data["timings"]:
        row = page.locator(f'[data-timing="{item["id"]}"]')
        await expect(row).to_contain_text(item["title"], timeout=15000)
        await expect(row.locator("td").nth(1)).to_have_text(number(item["count"]))
        shown = await row.locator("td").nth(2).inner_text()
        value = float(shown.split()[0]) * (1000 if shown.endswith(" s") else 1)
        assert abs(value - item["median_ms"]) <= max(0.51, item["median_ms"] * 0.05), (item["id"], shown)
    await expect(page.locator("[data-gas]")).to_contain_text(number(data["total_gas"]))
    await expect(page.get_by_text("Block timestamps are set by the simulator")).to_be_visible()
    await expect(page.get_by_text("CPU, memory, disk and network use are not measured")).to_be_visible()
    await fits(page, "performance")
    await shot(page, folder, "performance")


async def deployment(page, base, folder):
    await open_page(page, base, "/deployment")
    data = await api(page, base, "infrastructure/topology")
    services = {name: item for name, item in data["containers"].items() if item["kind"] == "SERVICE"}
    await expect(page.locator("[data-container]")).to_have_count(12)
    await expect(page.locator("[data-job]")).to_have_count(len(data["containers"]) - 12)
    for name, item in services.items():
        await expect(page.locator(f'[data-container="{name}"]')).to_contain_text(item["image"])
    await expect(page.locator('[data-container="kafka"]')).to_contain_text("Not reported")
    await expect(page.locator('[data-container="anvil"]')).to_contain_text("anvil/v")
    await fits(page, "deployment")
    await shot(page, folder, "deployment")
    await page.goto(f"{base}{HOME}/unknown")
    await expect(page.get_by_text("This page does not exist.")).to_be_visible()


async def links(page, base, folder):
    targets = {
        "anvil": ("Open transaction network", "/transaction-network"), "ml-worker": ("Open ML & Data Quality", "/ml-data-quality"),
        "alerts.critical": ("Investigate critical alerts", "/investigation?severity=CRITICAL"), "audit-worker": ("Open Blockchain Audit", "/blockchain-audit"),
        "simulation-runner": ("Open Transaction Lab", "/transaction-lab"),
    }  # fmt: skip
    for name, (label, path) in targets.items():
        await ready(page, base, f"?focus={name}")
        await page.get_by_role("link", name=label, exact=True).click()
        await expect(page).to_have_url(re.compile(re.escape(path)))
        await expect(page.get_by_role("heading", level=1)).to_be_visible()
        await page.go_back()
        await expect(page.locator(f'.infra-inspector[data-selected="{name}"]')).to_be_visible(timeout=15000)
    await open_page(page, base, "/performance")
    event = next(item for item in (await api(page, base, "infrastructure/status"))["stages"] if item["id"] == "anchoring")
    await page.locator('[data-stage="anchoring"]').get_by_role("link", name="Latest event").click()
    await expect(page.get_by_text(event["last_event_id"].split(":")[1][:8]).first).to_be_visible(timeout=15000)
    await page.get_by_role("link", name=re.compile("Back to the infrastructure")).click()
    await expect(page).to_have_url(re.compile("/infrastructure/performance"))


async def mock(page, change):
    """Change the real answer inside this browser only."""
    async def handle(route):
        result = change(None)
        if isinstance(result, int):
            return await route.fulfill(status=result, content_type="application/json", body='{"detail":"Temporarily unavailable"}')
        reply = await route.fetch()
        data = await reply.json()
        change(data)
        await route.fulfill(response=reply, body=json.dumps(data))

    await page.route("**/api/infrastructure/status", handle)


async def activity(page, base, folder):
    """New records are simulated in the browser. The live pipeline is not used."""
    grown = {"by": 0}
    calls = []

    def change(data):
        if data is None:
            calls.append(time.monotonic())
            return
        data["chain"]["latest_block"] += grown["by"]
        for stage in data["stages"]:
            if stage["id"] in ("execution", "inference"):
                stage["count"] += grown["by"]

    await mock(page, change)
    await ready(page, base)
    await expect(page.get_by_text("No new records or blocks since you opened this page.")).to_be_visible()
    await asyncio.sleep(6)
    await expect(page.locator(".infra-canvas .is-active")).to_have_count(0)  # An unchanged answer moves nothing.
    grown["by"] = 1
    await page.get_by_role("button", name="Refresh", exact=True).click()
    await expect(page.locator('[data-edge="simulation-runner>DeFiPlatform"]')).to_have_class(re.compile("is-active"))
    await expect(page.locator('[data-edge="transactions.enriched>ml-worker"]')).to_have_class(re.compile("is-active"))
    await expect(page.locator('[data-edge="audit-worker>AuditRegistry"]')).not_to_have_class(re.compile("is-active"))
    await page.locator(".infra-stage").screenshot(path=folder / "activity.png")
    log = page.locator(".infra-activity li")
    await expect(log).to_have_count(3)
    await expect(log.filter(has_text="ML inference: 1 more predictions")).to_have_count(1)
    await asyncio.sleep(3)
    await expect(page.locator(".infra-canvas .is-active")).to_have_count(0)  # The highlight ends by itself.

    # Pause stops the requests. Refresh still asks once.
    await page.get_by_role("button", name="Pause").click()
    await asyncio.sleep(0.5)
    count = len(calls)
    await asyncio.sleep(7)
    assert len(calls) == count, calls
    await page.get_by_role("button", name="Refresh", exact=True).click()
    await asyncio.sleep(1.5)
    assert len(calls) == count + 1
    await expect(page.get_by_text("Paused", exact=True)).to_be_visible()
    await page.get_by_role("button", name="Resume").click()
    await asyncio.sleep(1)
    assert len(calls) == count + 2
    # Leaving the workspace ends the polling.
    await page.get_by_role("link", name="Live Overview").first.click()
    await asyncio.sleep(1)
    count = len(calls)
    await asyncio.sleep(6)
    assert len(calls) == count


async def states(page, base, folder):
    shown = {}

    def change(data):
        if data is None:
            return shown.get("status")
        shown["edit"](data)

    def service(data, name, state, reason):
        data["services"][name] |= {"state": state, "reason": reason}

    def degraded(data):
        service(data, "ml-worker", "DEGRADED", "Its session is active, but it is not a settled consumer group member.")
        service(data, "collector", "STALE", "Its session is open but silent for more than 45 seconds.")
        service(data, "dashboard", "UNAVAILABLE", "Not reachable.")

    def outage(data):
        for name in ("kafka", "postgres"):
            data["sources"][name] |= {"ok": False, "error": "Not reachable", "elapsed_ms": None}
            service(data, name, "UNAVAILABLE", "Not reachable.")
        for name in ("collector", "session-producer", "enricher", "ml-worker", "audit-worker", "simulation-runner"):
            service(data, name, "UNKNOWN", "PostgreSQL could not be read, so its session cannot be checked.")
        data["kafka"] = data["database"] = data["stages"] = None

    shown["edit"] = degraded
    await mock(page, change)
    await ready(page, base, "?focus=ml-worker")
    before = await positions(page)
    for name, state in (("ml-worker", "DEGRADED"), ("collector", "STALE"), ("dashboard", "UNAVAILABLE"), ("kafka", "HEALTHY")):
        await expect(node(page, name)).to_have_attribute("data-state", state)
    await expect(page.locator('[data-total="HEALTHY"]')).to_have_text("9 healthy")
    await expect(page.locator(".infra-inspector")).to_contain_text("not a settled consumer group member")
    await shot(page, folder, "state-degraded")

    # A change of state keeps the layout. Unknown is not healthy, and missing is not zero.
    shown["edit"] = outage
    await page.get_by_role("button", name="Refresh", exact=True).click()
    await expect(node(page, "kafka")).to_have_attribute("data-state", "UNAVAILABLE")
    await expect(node(page, "ml-worker")).to_have_attribute("data-state", "UNKNOWN")
    await expect(node(page, "anvil")).to_have_attribute("data-state", "HEALTHY")
    assert await positions(page) == before
    for title in ("Consumer lag", "Severities", "Thresholds", "Outbox", "Awaiting prediction"):
        await expect(page.locator(f'.infra-inspector [data-fact="{title}"] dd').first).to_have_text("Unavailable")
    await node(page, "postgres").click()
    await expect(page.locator('.infra-inspector [data-fact="Records"] dd')).to_have_text("Unavailable")
    await shot(page, folder, "state-outage")
    await page.get_by_role("link", name="Streaming", exact=True).click()
    await expect(page.get_by_text("Offsets and lag are unknown, not zero.")).to_be_visible()
    await page.get_by_role("link", name="Pipeline and performance").click()
    await expect(page.get_by_text("the recorded stages are unknown")).to_be_visible()

    # The API stops answering. The last answer stays, but after 20 seconds nothing is healthy.
    shown["edit"] = lambda data: None
    await page.get_by_role("link", name="Topology", exact=True).click()
    await page.get_by_role("button", name="Refresh", exact=True).click()
    await expect(node(page, "kafka")).to_have_attribute("data-state", "HEALTHY")
    shown["status"] = 503
    await expect(page.get_by_text("Retrying", exact=True)).to_be_visible(timeout=12000)
    await expect(page.get_by_role("alert")).to_contain_text("The last answer stays visible")
    await expect(node(page, "kafka")).to_have_attribute("data-state", "HEALTHY")
    await expect(node(page, "kafka")).to_have_attribute("data-state", "STALE", timeout=25000)
    await expect(page.locator("[data-node][data-state=HEALTHY]")).to_have_count(0)
    await expect(page.locator(".infra-stale")).to_be_visible()
    await shot(page, folder, "state-stale")
    shown["status"] = None
    await expect(node(page, "kafka")).to_have_attribute("data-state", "HEALTHY", timeout=12000)
    await expect(page.get_by_role("alert")).to_have_count(0)

    # Without any answer, every state is unknown. The topology still opens.
    shown["status"] = 503
    await page.goto(base + HOME)
    await expect(page.locator("[data-node][data-state=UNKNOWN]")).to_have_count(12, timeout=15000)
    await expect(page.get_by_text("Unavailable", exact=True).first).to_be_visible()

    # A missing topology is reported and retried.
    attempts = []

    async def missing(route):
        attempts.append(1)
        await (route.fulfill(status=503, body="{}") if len(attempts) < 2 else route.continue_())

    shown["status"] = None
    await page.route("**/api/infrastructure/topology", missing)
    await page.goto(base + HOME)
    await expect(page.get_by_role("alert")).to_be_visible(timeout=15000)
    await expect(page.locator("[data-node]")).to_have_count(20, timeout=15000)


async def mobile(page, base, folder):
    for width in (390, 320, 768):
        await page.set_viewport_size({"width": width, "height": 844})
        for path in ("", "?focus=kafka", "/streaming", "/performance", "/deployment"):
            await open_page(page, base, path)
            await asyncio.sleep(0.3)
            await fits(page, f"{path} at {width}")
    await page.set_viewport_size({"width": 390, "height": 844})
    await ready(page, base)
    await shot(page, folder, "mobile")
    outside = await page.locator("[data-node], .infra-canvas").evaluate_all("all => all.filter(n => { const b = n.getBoundingClientRect(); return b.left < 0 || b.right > 390; }).length")
    assert outside == 0
    # A tap selects. The finger keeps scrolling the page over the graph.
    await node(page, "audit-worker").tap()
    await expect(page.locator('.infra-inspector[data-selected="audit-worker"]')).to_be_visible()
    await expect(page.locator(".infra-selection")).to_contain_text("Audit worker")
    covered = await page.evaluate("""() => {
      const box = e => e.getBoundingClientRect(), over = (a, b) => a.left < b.right && b.left < a.right && a.top < b.bottom - 1 && b.top < a.bottom - 1;
      const cards = [...document.querySelectorAll('.infra-node:not(.is-dim).is-service')].filter(n => !n.classList.contains('kind-BROKER') && !n.classList.contains('kind-CHAIN'));
      return ['audit-worker>postgres', 'audit-worker>evidence-files'].filter(id => cards.some(c => over(box(document.querySelector(`[data-label="${id}"]`)), box(c.querySelector('rect')))));
    }""")
    assert not covered, covered
    await shot(page, folder, "mobile-audit")
    assert await page.locator(".infra-canvas > svg").evaluate("s => getComputedStyle(s).touchAction") == "pan-y"
    await page.get_by_role("link", name="Show details").click()
    await expect(page.locator(".infra-inspector h2")).to_be_in_viewport()


PARTS = (topology, inspection, interactions, streaming, performance, deployment, links, activity, states, mobile)


async def main(base, folder, only):
    folder.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        for part in PARTS:
            if only and part.__name__ not in only:
                continue
            context = await browser.new_context(viewport={"width": 1440, "height": 900}, has_touch=part is mobile)
            page = await context.new_page()
            errors, writes = [], []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("console", lambda message: errors.append(message.text)
                    if message.type == "error" and part is not states else None)
            page.on("request", lambda request: writes.append(request.url) if request.method != "GET" else None)
            await part(page, base, folder)
            assert not errors and not writes, (errors, writes)
            await context.close()
            print(f"{part.__name__}: passed", flush=True)
        await browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:3000")
    parser.add_argument("--screenshots", type=Path, default=Path("data/frontend/phase6.7"))
    parser.add_argument("--only", nargs="+", choices=[part.__name__ for part in PARTS])
    args = parser.parse_args()
    asyncio.run(main(args.url.rstrip("/"), args.screenshots, args.only))
