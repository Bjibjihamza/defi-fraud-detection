"""Verify the Blockchain Audit workspace in Chromium. Read-only: it submits no transaction.

Verification results come from the running verifier and registry. Pending, missing, conflicting,
historical and unavailable states are simulated by changing responses inside the test browser;
each of those checks is in states(). Stored records and evidence are never modified.
"""

import argparse
import asyncio
import copy
import hashlib
import json
import re
from pathlib import Path
from urllib.parse import quote, urlsplit

from playwright.async_api import async_playwright, expect

from tests.browse_phase64 import api, fits, shot, shows

AUDIT = "/blockchain-audit"


def sha(content):
    return "0x" + hashlib.sha256(content).hexdigest()


def distance(first, second):
    return (int(first, 16) ^ int(second, 16)).bit_count()


async def proofs(page, base, query=""):
    return await api(page, base, f"audit/proofs?{query}")


async def evidence(page, base, alert_id):
    reply = await page.request.get(f"{base}/api/audit/proofs/{alert_id}/evidence")
    assert reply.ok
    return await reply.body()


def panel(page, name):
    return page.locator(f"section:has(#aud-{name})")


async def digest(area, label, value):
    await expect(area.locator(f'[data-digest="{label}"] code')).to_have_attribute("aria-label", value)


async def result(area, status, content=None, anchored=None):
    box = area.locator(f'.aud-result[data-status="{status}"]')
    await expect(box).to_be_visible(timeout=15000)
    if content is not None:
        await digest(box, "Calculated SHA-256", sha(content))
    if anchored:
        await digest(box, "Anchored SHA-256", anchored)
    return box


async def saved(page, button):
    async with page.expect_download() as download:
        await button.click()
    file = await download.value
    return file.suggested_filename, Path(await file.path()).read_bytes()


async def overview(page, base, folder):
    await page.goto(base + AUDIT)
    data = await api(page, base, "audit/summary")
    states = data["states"]
    await expect(panel(page, "performance").locator("figure")).to_have_count(3, timeout=15000)
    for label, value in {
        "Audit proofs": data["total"],
        "Recorded as confirmed": states["CONFIRMED"],
        "Pending anchors": states.get("PENDING", 0) + states.get("SUBMITTED", 0),
        "Canonical / historical": f"{data['canonical']} / {data['historical']}",
        "Total anchor gas": f"{data['total_gas']:,}",
        "Mean anchor submission to receipt": f"{round(data['submission_to_receipt_ms']['mean'])} ms",
        "Mean alert to confirmed proof": f"{round(data['alert_to_confirmation_ms']['mean'])} ms",
    }.items():
        await expect(page.locator(f'[data-stat="{label}"] dd')).to_have_text(str(value))
    # Recorded confirmations must not be presented as a verification.
    await expect(page.locator("main")).not_to_contain_text("Verified")
    first = panel(page, "performance").locator("figure").first
    await expect(first).to_contain_text(f"n = {data['total']}")
    await expect(first.locator("li")).to_have_count(len(data["samples"]))
    await expect(panel(page, "performance")).to_contain_text("local Anvil")
    await expect(panel(page, "meaning")).to_contain_text("not proof of fraud")
    await fits(page, "overview")
    await shot(page, folder, "desktop-overview")
    await first.locator("li a").last.click()
    await expect(page).to_have_url(re.compile(data["samples"][-1]["alert_id"]))
    await page.go_back()
    await panel(page, "states").get_by_role("link", name="Anchor confirmed").click()
    await shows(page, renamed(await proofs(page, base, "limit=25&sort=confirmed&state=CONFIRMED")))


def renamed(data):
    """shows() compares event_id, and proof rows are identified by their alert."""
    return data | {"items": [{"event_id": item["alert_id"]} for item in data["items"]]}


async def explorer(page, base, folder):
    async def same(query):
        data = await proofs(page, base, query)
        await shows(page, renamed(data))
        return data

    await page.goto(f"{base}{AUDIT}/proofs")
    data = await same("limit=25&sort=confirmed")
    await fits(page, "explorer")
    await shot(page, folder, "desktop-proofs")
    await page.get_by_role("button", name="Next", exact=True).click()
    await same("limit=25&offset=25&sort=confirmed")
    await page.go_back()
    await same("limit=25&sort=confirmed")
    header = page.get_by_role("columnheader")
    for column, key in (("Gas", "gas"), ("Risk score", "score"), ("Block", "block"), ("Operation", "operation")):
        for way in ("desc", "asc"):
            await header.filter(has_text=column).get_by_role("button").click()
            await same(f"limit=25&sort={key}&direction={way}")
    await page.goto(f"{base}{AUDIT}/proofs")
    filters = page.get_by_role("region", name="Proof filters")
    item = data["items"][7]
    clear = filters.get_by_role("button", name="Clear filters")
    for label, key, name in (
        ("Alert ID", "alert_id", "alert_id"),
        ("DeFi transaction hash", "original_tx_hash", "tx_hash"),
        ("Anchor transaction hash", "anchor_tx_hash", "anchor_tx_hash"),
        ("Evidence digest", "digest", "digest"),
    ):
        await filters.get_by_label(label, exact=True).fill(item[key])
        found = await same(f"limit=25&sort=confirmed&{name}={item[key]}")
        assert found["total"] == 1
        await clear.click()
        await same("limit=25&sort=confirmed")
    start = item["confirmed_at"][:16]
    await filters.get_by_label("Confirmed from (UTC)").fill(start)
    await filters.get_by_role("button", name="Loan repaid").click()
    await filters.get_by_label("Anchor status").select_option("CONFIRMED")
    await filters.get_by_label("Event revisions").select_option("canonical")
    query = f"limit=25&sort=confirmed&start={start}:00Z&operation=LOAN_REPAID&state=CONFIRMED&scope=canonical"
    found = await same(query)
    assert 0 < found["total"] < data["total"]
    await page.reload()
    await same(query)
    # Opening a proof and returning keeps the filters.
    await page.locator("[data-event]").first.get_by_role("link", name="Open proof").click()
    await expect(panel(page, "evidence")).to_be_visible()
    await page.get_by_role("link", name="Back to proofs").click()
    await same(query)
    await filters.get_by_label("Event revisions").select_option("historical")
    await expect(page.get_by_text("No proofs match these filters.")).to_be_visible()
    await filters.get_by_label("Evidence digest").fill("xyz")
    await filters.get_by_label("Evidence digest").press("Enter")
    await expect(filters.get_by_text("Start with 0x")).to_be_visible()


async def details(page, base, folder, item):
    alert_id = item["alert_id"]
    raw = await evidence(page, base, alert_id)
    assert sha(raw) == item["digest"]
    await page.goto(f"{base}{AUDIT}/proofs/{alert_id}")
    area = panel(page, "evidence")
    for label in ("Calculated by your browser", "Stored with the proof", "Read from AuditRegistry"):
        await digest(area, label, item["digest"])
    stored = await api(page, base, f"audit/proofs/{alert_id}")
    anchor, event = panel(page, "anchor"), panel(page, "event")
    cost = f"{int(stored['gas_cost_wei']):019d}"
    cost = f"{cost[:-18]}.{cost[-18:]}".rstrip("0")
    for text in (item["anchor_tx_hash"], stored["registry_address"], "31337", f"{item['gas_used']:,}",
                 f"{cost} test ETH", "Success (1), same block", "Found, same digest", "not a DeFi operation"):
        await expect(anchor).to_contain_text(text)
    for text in (item["original_tx_hash"], alert_id, stored["model_version"], "not proof of fraud"):
        await expect(event).to_contain_text(text)
    lifecycle = panel(page, "lifecycle")
    for stage, at in {
        "Critical alert generated": stored["raised_at"],
        "Anchor requested": stored["requested_at"],
        "Evidence prepared": stored["evidence"]["recorded_at"],
        "Anchor transaction submitted": stored["submitted_at"],
        "Receipt observed": stored["receipt_observed_at"],
        "Proof confirmed": stored["confirmed_at"],
    }.items():
        await expect(lifecycle.locator(f'[data-stage="{stage}"] time')).to_have_attribute("datetime", at)
    await expect(lifecycle.locator('[data-stage="Digest calculated"]')).to_contain_text("Not recorded")
    live = lifecycle.locator('[data-stage="Independent verification"]')
    await expect(live).to_contain_text("Not performed")

    # Nothing is called verified before the user asks for it.
    await expect(area.locator('.aud-result[data-status="NONE"]')).to_be_visible()
    await area.get_by_role("button", name="Verify original").click()
    await result(area, "VERIFIED", raw, item["digest"])
    await expect(live).to_contain_text("Verified")
    await shot(page, folder, "desktop-proof-verified")

    await area.get_by_role("button", name="Exact text").click()
    assert await area.locator("pre").text_content() == raw.decode()
    await area.get_by_role("button", name="Formatted").click()
    shown = await area.locator("pre").text_content()
    assert json.loads(shown) == json.loads(raw) and shown != raw.decode()
    name, content = await saved(page, area.get_by_role("button", name="Download exact bytes"))
    assert content == raw and name == f"{alert_id[2:]}.json"

    upload = area.locator('input[type="file"]')
    await upload.set_input_files({"name": name, "mimeType": "application/json", "buffer": content})
    await expect(area.get_by_text(f"Local file “{name}”")).to_be_visible(timeout=15000)
    await result(area, "VERIFIED", raw, item["digest"])
    # Hostile names and content are only ever shown as text.
    hostile = b"<script>window.hacked=1</script>"
    await upload.set_input_files({"name": "<img src=x onerror=alert(1)>.html", "mimeType": "text/html", "buffer": hostile})
    await result(area, "MISMATCH", hostile, item["digest"])
    assert await page.evaluate("window.hacked") is None and await page.locator("main img").count() == 0
    for buffer, message in ((b"x" * 65537, "larger than the 64 KiB limit"), (b"", "file is empty")):
        await upload.set_input_files({"name": "a.json", "mimeType": "application/json", "buffer": buffer})
        await expect(area.get_by_role("alert")).to_contain_text(message)

    await area.locator('[data-digest="Stored with the proof"]').get_by_role("button").click()
    assert await page.evaluate("navigator.clipboard.readText()") == item["digest"]
    await fits(page, "details")


async def lab(page, base, folder, item):
    alert_id, anchored = item["alert_id"], item["digest"]
    raw = await evidence(page, base, alert_id)
    amount = json.loads(raw)["amount_raw"]
    report = {}
    await page.goto(f"{base}{AUDIT}/lab")
    await page.get_by_label("Confirmed proof").select_option(alert_id)
    await expect(page).to_have_url(re.compile(alert_id))
    first, second, edit, compare = (panel(page, name) for name in ("original", "copy", "modify", "compare"))
    verify = second.get_by_role("button", name="Verify modified copy")
    restore = second.get_by_role("button", name="Restore original")
    text = edit.get_by_label("Raw text of the copy")
    await first.get_by_role("button", name="Verify original").click()
    await result(first, "VERIFIED", raw, anchored)
    await expect(compare.locator('[data-change="none"]')).to_be_visible()

    async def check(name, content, change):
        """Verify the candidate and compare every shown number with Python's own result."""
        await expect(second.locator('.aud-result[data-status="NONE"]')).to_be_visible()
        await digest(second, "Copy SHA-256", sha(content))
        await verify.click()
        await result(second, "VERIFIED" if content == raw else "MISMATCH", content, anchored)
        bits = distance(sha(raw), sha(content))
        for label, value in (("Differing bits", f"{bits} of 256"), ("Difference", f"{bits / 2.56:.1f}%"),
                             ("Digests", "Different" if bits else "Identical")):
            await expect(compare.locator(f'[data-stat="{label}"] dd')).to_have_text(value)
        await expect(compare.locator(".aud-grid .is-different")).to_have_count(bits)
        await digest(compare, "Anchored SHA-256", anchored)
        await expect(compare.locator(f'[data-change="{change}"]')).to_be_visible()
        report[name] = bits

    await edit.get_by_role("button", name="Change one amount digit").click()
    changed = str(int(amount[0]) % 9 + 1) + amount[1:]
    one = raw.replace(amount.encode(), changed.encode(), 1)
    await check("one digit", one, "fields")
    await expect(compare.locator("tbody tr")).to_have_count(1)
    await expect(compare.locator("tbody tr")).to_contain_text("amount_raw")
    _, copied = await saved(page, second.get_by_role("button", name="Download modified copy"))
    assert copied == one
    await shot(page, folder, "desktop-lab-mismatch")
    await restore.click()
    await check("restored", raw, "none")

    for field, value, old in (("risk_score", "12.5", None), ("severity", "NORMAL", '"severity":"CRITICAL"')):
        await edit.get_by_label("Field").select_option(field)
        await edit.get_by_label("New value").fill(value)
        await edit.get_by_role("button", name="Apply value").click()
        source = old or re.search(r'"risk_score":[0-9.]+', raw.decode())[0]
        new = f'"severity":"{value}"' if old else f'"risk_score":{value}'
        await check(field, raw.replace(source.encode(), new.encode(), 1), "fields")
        await restore.click()
    await edit.get_by_role("button", name="Add a space").click()
    await check("added space", raw + b" ", "bytes")
    await edit.get_by_role("button", name="Remove last whitespace").click()
    await check("space removed again", raw, "none")
    await edit.get_by_role("button", name="Remove last whitespace").click()
    await check("line break removed", raw[:-1], "bytes")
    await text.fill("{not json")
    await check("malformed JSON", b"{not json", "invalid")
    await text.fill("")
    await expect(verify).to_be_disabled()
    await text.fill("é" * 32769)
    await expect(second.get_by_role("alert")).to_contain_text("64 KiB")
    await expect(verify).to_be_disabled()
    crlf = raw.replace(b"\n", b"\r\n")
    await edit.locator('input[type="file"]').set_input_files({"name": "a", "mimeType": "", "buffer": crlf})
    await expect(edit).to_contain_text("cannot be edited here")
    await check("CRLF file", crlf, "invalid")
    await restore.click()
    await check("final restore", raw, "none")
    _, copied = await saved(page, first.get_by_role("button", name="Download original"))
    assert copied == raw == await evidence(page, base, alert_id)
    await fits(page, "lab")
    return report


async def navigation(page, base, item):
    """Links between the workspaces and browser history."""
    target = re.compile(f"{AUDIT}/proofs/{item['alert_id']}")
    event = f"/investigation/{quote(item['event_id'], safe='')}"
    await page.goto(f"{base}{event}?section=audit")
    await page.get_by_role("link", name="Verify evidence in Blockchain Audit").click()
    await expect(page).to_have_url(target)
    await page.get_by_role("link", name="Back to the investigation").click()
    await expect(page).to_have_url(re.compile(re.escape(event) + r"\?section=audit"))
    await page.goto(f"{base}/transaction-network?mode=individual&tx={item['original_tx_hash']}&focus={quote(item['event_id'])}")
    await page.get_by_role("link", name="Open audit proof").click(timeout=15000)
    await expect(page).to_have_url(target)
    await page.get_by_role("link", name="Back to the graph").click()
    await expect(page).to_have_url(re.compile("/transaction-network.*mode=individual"))
    await page.goto(base)
    await page.get_by_role("link", name="Open proof").first.click(timeout=15000)
    await expect(page).to_have_url(re.compile(f"{AUDIT}/proofs/0x"))
    await page.get_by_role("link", name="Back to Live Overview").click()
    await expect(page.get_by_role("heading", name="Live Overview")).to_be_visible()
    await page.goto(f"{base}{AUDIT}?alert={item['alert_id']}")
    await expect(page).to_have_url(target)
    await page.get_by_role("link", name="Investigate transaction").click()
    await expect(page).to_have_url(re.compile(re.escape(event)))
    await page.go_back()
    await page.get_by_role("link", name="Try to tamper with a copy").click()
    await expect(panel(page, "copy")).to_be_visible()
    await page.go_back()
    await expect(panel(page, "evidence")).to_be_visible()
    # A finished Lab run links its alert to the proof.
    for run in (await api(page, base, "lab/runs?limit=20"))["items"]:
        full = await api(page, base, f"lab/runs/{run['run_id']}")
        steps = [s for s in full["steps"] if s["alert"] and s["proof"]]
        if steps:
            await page.goto(f"{base}/transaction-lab?run={run['run_id']}")
            linked = page.get_by_role("link", name="Open audit proof")
            if await linked.count() == 0:
                await asyncio.sleep(2)
            return bool(await linked.count())
    return None


async def states(page, base, folder, item):
    """Simulated in the browser. The live system has only confirmed, canonical proofs."""
    path = f"/api/audit/proofs/{item['alert_id']}"
    address = f"{base}{AUDIT}/proofs/{item['alert_id']}"
    stored = await api(page, base, path[5:])
    area = panel(page, "evidence")

    def reply(body, status=200):
        async def handler(route):
            await route.fulfill(status=status, json=body)
        return handler

    is_detail = re.compile(re.escape(path) + "$")
    verify = f"**/api/proofs/{item['alert_id']}/verify"
    raw = await evidence(page, base, item["alert_id"])
    await page.goto(address)
    answer = {"schema_version": 1, "alert_id": item["alert_id"], "file_digest": sha(raw), "registry_digest": None,
              "event_digest": None, "issuer": None, "anchor_tx_hash": None, "anchor_block": None,
              "additional_confirmations": None, "reason": None}
    for body, status, shown in (
        (answer | {"status": "PENDING"}, 200, "PENDING"),
        (answer | {"status": "MISSING"}, 200, "MISSING"),
        (answer | {"status": "UNAVAILABLE", "reason": "ConnectionError"}, 503, "UNAVAILABLE"),
        # None of these may look like a success.
        (answer | {"status": "VERIFIED"}, 503, "ERROR"),
        (answer | {"status": "VERIFIED", "file_digest": "0x" + "0" * 64}, 200, "ERROR"),
        (answer | {"status": "VERIFIED", "alert_id": "0x" + "0" * 64}, 200, "ERROR"),
        ({"detail": "Too large"}, 413, "ERROR"),
        ({}, 200, "ERROR"),
    ):
        await page.route(verify, reply(body, status))
        await area.get_by_role("button", name="Verify original").click()
        await result(area, shown)
        await expect(area.locator('[data-status="VERIFIED"]')).to_have_count(0)
        if shown == "UNAVAILABLE":
            await shot(page, folder, "simulated-registry-unavailable")
        await page.unroute(verify)
    await page.route(verify, lambda route: route.abort())
    await area.get_by_role("button", name="Verify original").click()
    await result(area, "ERROR")
    await page.unroute(verify)

    pending = copy.deepcopy(stored)
    pending["proof"] |= {"state": "PENDING", "anchor_tx_hash": None, "anchor_block": None, "gas_used": None, "confirmed_at": None}
    pending |= dict.fromkeys(("submitted_at", "receipt_observed_at", "confirmed_at", "gas_cost_wei", "effective_gas_price"))
    pending["evidence"] = {"available": False, "size": None, "file_name": None, "recorded_at": None}
    historical = copy.deepcopy(stored)
    historical["proof"] |= {"canonical": False, "state": "CONFLICT", "retryable": False}
    historical |= {"last_error": "ProofConflict", "anchor_orphaned_at": stored["confirmed_at"]}
    for body, texts in (
        (pending, ("Anchor pending", "Not submitted", "has not been prepared yet", "Not recorded")),
        (historical, ("Conflict", "historical", "ProofConflict, not retried", "anchor block was replaced")),
    ):
        await page.route(is_detail, reply(body))
        await page.goto(address)
        for text in texts:
            await expect(page.locator("main")).to_contain_text(text)
        await page.unroute(is_detail)
    await expect(page.get_by_role("link", name="Show in graph")).to_have_count(0)

    empty = {"schema_version": 1, "chain_id": 31337, "latest_block": 9, "registry_address": stored["registry_address"], "registry": None, "receipt": None}
    for body, status, text in (
        (empty, 200, "No entry for this alert"),
        ({"detail": "Local blockchain data is unavailable"}, 503, "Local blockchain data is unavailable"),
    ):
        await page.route("**/chain", reply(body, status))
        await page.goto(address)
        await expect(panel(page, "anchor")).to_contain_text(text)
        await expect(area.locator('[data-digest="Read from AuditRegistry"]')).to_contain_text("Not available")
        await page.unroute("**/chain")
    await page.route("**/evidence", reply({"detail": "No evidence file is stored for this proof"}, 404))
    await page.goto(address)
    await expect(area.get_by_role("alert")).to_contain_text("No evidence file is stored")
    await expect(area.get_by_role("button", name="Verify original")).to_be_disabled()
    await page.unroute("**/evidence")

    gate = asyncio.Event()

    async def hold(route):
        await gate.wait()
        await route.continue_()

    await page.route("**/api/audit/**", hold)
    await page.goto(base + AUDIT)
    await expect(page.get_by_role("status", name="Loading audit summary")).to_be_visible()
    gate.set()
    await expect(panel(page, "performance")).to_be_visible(timeout=15000)
    await page.unroute("**/api/audit/**")
    await page.route("**/api/audit/**", reply({"detail": "x"}, 503))
    for suffix in ("", "/proofs", "/lab"):
        await page.goto(base + AUDIT + suffix)
        await expect(page.locator("main").get_by_role("alert").first).to_be_visible()
    await page.unroute("**/api/audit/**")
    for suffix, text in (("/proofs/0x12", "valid alert identifier"), ("/proofs/0x" + "0" * 64, "No audit proof exists"),
                         ("/nothing", "does not exist"), ("/lab?alert=../x", "valid alert identifier")):
        await page.goto(base + AUDIT + suffix)
        await expect(page.locator("main")).to_contain_text(text)


async def mobile(page, base, folder, item):
    for name, path in (("overview", ""), ("proofs", "/proofs"), ("proof", f"/proofs/{item['alert_id']}"), ("lab", f"/lab?alert={item['alert_id']}")):
        await page.goto(base + AUDIT + path)
        if name == "lab":
            await panel(page, "modify").get_by_role("button", name="Change one amount digit").click()
            await panel(page, "copy").get_by_role("button", name="Verify modified copy").click()
            await result(panel(page, "copy"), "MISMATCH")
        elif name == "proof":
            await panel(page, "evidence").get_by_role("button", name="Verify original").click()
            await result(panel(page, "evidence"), "VERIFIED")
        else:
            await expect(page.locator("figure, [data-event]").first).to_be_visible(timeout=15000)
        await fits(page, name)
        await shot(page, folder, f"mobile-{name}")


PARTS = ("overview", "explorer", "details", "lab", "navigation", "states", "mobile")


async def run(base, folder, parts):
    folder.mkdir(parents=True, exist_ok=True)
    errors, writes, hosts, report = [], [], set(), {}
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()

        async def tab(**options):
            context = await browser.new_context(permissions=["clipboard-read", "clipboard-write"], reduced_motion="reduce", **options)
            page = await context.new_page()
            page.set_default_timeout(15000)
            page.on("pageerror", lambda error: errors.append(str(error)))

            def seen(request):
                url = urlsplit(request.url)
                if url.scheme != "blob":
                    hosts.add(url.netloc)
                # The only permitted POST is the read-only verifier.
                if request.method != "GET" and not re.fullmatch(r"/api/proofs/0x[0-9a-f]{64}/verify", url.path):
                    writes.append((request.method, request.url))

            page.on("request", seen)
            return page

        page = await tab(viewport={"width": 1440, "height": 1000})
        before = await api(page, base, "metrics")
        item = (await proofs(page, base, "limit=1&sort=confirmed"))["items"][0]
        for name, part in (("overview", overview), ("explorer", explorer)):
            if name in parts:
                await part(page, base, folder)
        if "details" in parts:
            await details(page, base, folder, item)
        if "lab" in parts:
            report["differing_bits"] = await lab(page, base, folder, item)
        if "navigation" in parts:
            report["lab_run_links_to_proof"] = await navigation(page, base, item)
        if "states" in parts:
            await states(page, base, folder, item)
        if "mobile" in parts:
            phone = await tab(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True)
            await mobile(phone, base, folder, item)
        after = await api(page, base, "metrics")
        for key in ("transactions", "predictions", "alerts", "confirmed_proofs"):
            assert before[key] == after[key], key
        assert not errors, errors
        assert not writes, writes
        assert hosts <= {urlsplit(base).netloc}, hosts
        await browser.close()
    print(json.dumps({"parts": list(parts), "status": "ok"} | report, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:3000")
    parser.add_argument("--output", type=Path, default=Path("data/frontend/phase6.5"))
    parser.add_argument("--only", choices=PARTS, action="append")
    options = parser.parse_args()
    asyncio.run(run(options.base, options.output, options.only or list(PARTS)))
