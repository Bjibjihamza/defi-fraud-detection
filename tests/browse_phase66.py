"""Verify the Machine Learning & Data Quality workspace in Chromium. Read-only.

Shown values are compared with the API, which tests/verify_phase66.py and test_phase66_ml.py
reconcile with the artifacts. Failure and empty states come from responses changed inside the
test browser. --only runs one part, so that parts can run side by side.
"""

import argparse
import asyncio
import json
import re
from pathlib import Path
from urllib.parse import quote

from playwright.async_api import async_playwright, expect

from tests.browse_phase64 import api, fits, shot

ML = "/ml-data-quality"
VIEWS = {
    "overview": ("", "Deployed model"),
    "evaluation": ("/evaluation", "Confusion matrix"),
    "quality": ("/data-quality", "Model inputs"),
    "shift": ("/shift", "Known limitation: live repayments"),
    "explainability": ("/explainability", "One event"),
}


def number(value):
    return f"{value:,}"


def percent(value):
    return "Not defined" if value is None else f"{value * 100:.2f}%"


async def open_view(page, base, name, query=""):
    path, heading = VIEWS[name]
    await page.goto(base + ML + path + query)
    await expect(page.get_by_role("heading", name=heading, exact=True)).to_be_visible(timeout=15000)


async def overview(page, base, folder):
    await open_view(page, base, "overview")
    model = (await api(page, base, "ml/model"))["model"]
    facts = page.locator("section:has(#ml-model)")
    await expect(facts).to_contain_text(model["version"])
    await expect(facts.get_by_role("button", name=re.compile(model["sha256"]))).to_be_visible()
    parameters = page.locator("section:has(#ml-parameters)")
    for name, value in model["parameters"].items():
        await expect(parameters).to_contain_text(f"{name} = {value}")
    for operation, values in model["calibration"].items():
        row = page.locator(f'section:has(#ml-calibration) [data-operation="{operation}"]')
        await expect(row).to_contain_text(number(values["validation_normals"]))
        await expect(row).to_contain_text(f"{values['critical']:.4f}")
    await expect(page.locator(".ml-flow li")).to_have_count(8)
    await expect(page.locator("section:has(#ml-calibration)")).to_contain_text("not a probability of fraud")
    selected = page.locator("section:has(#ml-selection) tr.is-selected")
    await expect(selected).to_contain_text("Random Forest")
    await expect(selected).to_contain_text("Supervised")
    await fits(page, "overview")
    await shot(page, folder, "overview")


async def evaluation(page, base, folder):
    await open_view(page, base, "evaluation")
    for level in ("elevated", "critical"):
        await page.get_by_role("button", name=level.title(), exact=True).click()
        data = await api(page, base, "ml/evaluation?scope=ALL")
        for name, model in data["models"].items():
            row = page.locator(f'[data-model="{name}"]')
            metric = model["result"][level]
            await expect(row.locator('[data-metric="precision"]')).to_have_text(percent(metric["precision"]))
            await expect(row.locator('[data-metric="recall"]')).to_have_text(percent(metric["recall"]))
            await expect(row.locator('[data-metric="fpr"]')).to_have_text(percent(metric["false_positive_rate"]))
            await expect(row.locator('[data-metric="ap"]')).to_have_text(f"{metric['pr_auc_average_precision']:.3f}")
        [[tn, fp], [fn, tp]] = data["models"]["random_forest"]["result"][level]["confusion_matrix"]
        for cell, value in {"tn": tn, "fp": fp, "fn": fn, "tp": tp}.items():
            button = page.locator(f'[data-cell="{cell}"]')
            await expect(button.locator("strong")).to_have_text(number(value))
            await button.click()
            await expect(page.locator("section:has(#ml-matrix) [role=status]")).to_contain_text(number(value))
    await page.get_by_role("button", name="Elevated", exact=True).click()
    await shot(page, folder, "evaluation")

    # Both curves read all four models at the pointer.
    for label in ("Precision-recall curves on the test split", "ROC curves on the test split"):
        chart = page.get_by_role("img", name=label)
        await chart.scroll_into_view_if_needed()
        await expect(chart.locator("path[data-series]")).to_have_count(4)
        await chart.hover(position={"x": 200, "y": 100})
        await expect(page.locator(".ml-tip span")).to_have_count(4)

    slider = page.get_by_role("slider", name=re.compile("Threshold to explore"))
    sweep = data["models"]["random_forest"]["result"]["sweep"]
    await slider.fill("80")
    [_, tn, fp, fn, tp] = next(point for point in sweep if point[0] == 80)
    area = page.locator("section:has(#ml-threshold)")
    await expect(area.locator('[data-explore="recall"]')).to_have_text(percent(tp / (tp + fn)))
    await expect(area.locator('[data-explore="precision"]')).to_have_text(percent(tp / (tp + fp)))
    await expect(area.locator('[data-explore="flagged"]')).to_have_text(f"{number(tp + fp)} of {number(tn + fp + fn + tp)}")
    await expect(area).to_contain_text("Offline analysis only")
    await area.screenshot(path=folder / "evaluation-threshold.png")
    await area.get_by_role("button", name="Return to 95").click()
    await expect(slider).to_have_value("95")

    # Selections are kept in the URL, and a scope without anomalies has no curves.
    await page.locator('[data-model="global_iforest"] button').click()
    await expect(page).to_have_url(re.compile("model=global_iforest"))
    await page.get_by_role("combobox", name=re.compile("^Operations")).select_option("LOAN_REPAID")
    await expect(page.get_by_text("The test split has no anomalous repayments")).to_be_visible()
    await expect(page.locator('[data-model="random_forest"] [data-metric="precision"]')).to_have_text("Not defined")
    await expect(page.locator("#ml-pr")).to_have_count(0)
    await page.reload()
    await expect(page.locator('[data-model="global_iforest"]')).to_have_class("is-selected")

    original = page.locator("section:has(#ml-original)")
    await expect(original.locator('[data-original="isolation_forest"]')).to_contain_text("74.88%")
    await expect(original).to_contain_text("Do not compare these numbers with the results above")


async def quality(page, base, folder):
    await open_view(page, base, "quality")
    data, live = await api(page, base, "ml/datasets"), await api(page, base, "ml/quality")
    for item in data["datasets"]:
        row = page.locator(f'[data-dataset="{item["key"]}"]')
        for value in (item["events"], item["normal"], item["anomalous"]):
            await expect(row).to_contain_text(number(value))
        await expect(row).to_contain_text(str(item["seed"]))
    for check in data["checks"] + live["checks"]:
        shown = page.locator(f'[data-check="{check["id"]}"]').filter(has_text=check["title"]).first
        state = "passed" if check["passed"] == check["total"] else "exceptions"
        await expect(shown).to_have_attribute("data-state", state)
        await expect(shown).to_contain_text(f"{number(check['passed'])} of {number(check['total'])}")
    await expect(page.locator('section:has(#ml-leakage) [data-check="point_in_time"]')).to_contain_text("Recorded result")
    await expect(page.locator("section:has(#ml-missing)")).to_contain_text("Absent by design")
    for timing in live["timings"]:
        await expect(page.locator(f'[data-timing="{timing["id"]}"]')).to_contain_text(timing["title"])
    features = page.locator("section:has(#ml-features)")
    await expect(features.locator("[data-feature]")).to_have_count(11)
    await fits(page, "data-quality")
    await shot(page, folder, "data-quality")

    await features.locator('[data-feature="amount"] button').click()
    chart = features.get_by_role("img", name="Amount distribution")
    await expect(chart).to_be_visible()
    await expect(features.locator(".ml-legend")).to_contain_text("Normal (n = 8,685)")
    await features.get_by_label("Split").select_option("test")
    await expect(features.locator(".ml-legend")).to_contain_text("Anomalous (n = 1,560)")
    await features.get_by_role("button", name="By operation").click()
    await expect(features.locator(".ml-legend")).to_contain_text("Loan repaid (n = 1,335)")
    await features.screenshot(path=folder / "features.png")
    await features.locator('[data-feature="new_recipient"] button').click()
    await expect(features.get_by_role("region", name="First payment to this recipient by group")).to_be_visible()


async def shift(page, base, folder):
    await open_view(page, base, "shift")
    data = await api(page, base, "ml/shift")
    repaid = data["operations"]["LOAN_REPAID"]
    found = repaid["severities"]
    flagged = found.get("CRITICAL", 0) + found.get("ELEVATED", 0)
    notice = page.locator("section:has(#ml-repayments)")
    await expect(notice).to_contain_text(f"{flagged} of {repaid['events']} live repayments were flagged")
    await expect(notice).to_contain_text(f"{found['CRITICAL']} critical, {found['ELEVATED']} elevated")
    await expect(notice).to_contain_text("Recall for anomalous repayments is unmeasured")
    await expect(page.locator("section:has(#ml-rates)")).to_contain_text("Not measurable: live accuracy, precision, recall")
    for operation, item in data["operations"].items():
        for severity in ("NORMAL", "ELEVATED", "CRITICAL"):
            cell = page.locator(f'section:has(#ml-rates) [data-operation="{operation}"] [data-severity="{severity}"]')
            await expect(cell).to_contain_text(f"{item['severities'].get(severity, 0)} (")
    for item in data["comparisons"]:
        cell = page.locator(f'[data-difference="{item["feature"]}:{item["operation"]}"]')
        await expect(cell).to_have_text("—" if item["distance"] is None else f"{item['distance']:.2f}")
    await fits(page, "shift")
    await shot(page, folder, "shift")
    await page.locator('[data-difference="active_loans:LOAN_ISSUED"]').click()
    await expect(page.get_by_role("heading", name="Active loans before the event: loans issued")).to_be_visible()
    await expect(page).to_have_url(re.compile("feature=active_loans&operation=LOAN_ISSUED"))
    detail = page.locator("section:has(#ml-shift-detail)")
    await expect(detail.locator(".ml-legend")).to_contain_text(f"Live (n = {data['operations']['LOAN_ISSUED']['events']})")


async def explainability(page, base, folder):
    await open_view(page, base, "explainability")
    data = await api(page, base, "ml/explainability")
    for item in data["importance"]["features"]:
        row = page.locator(f'section:has(#ml-permutation) [data-importance="{item["feature"]}"]')
        assert abs(float(await row.get_attribute("data-value")) - item["permutation_mean"]) < 1e-12
    await expect(page.locator("section:has(#ml-kinds)")).to_contain_text("not interchangeable")
    covered = await api(page, base, "ml/coverage")
    await expect(page.locator("section:has(#ml-coverage)")).to_contain_text(f"{covered['explained']} of {covered['predictions']} current predictions")
    built = data["generated_at"][:19].replace("T", " ") + " UTC"
    await expect(page.locator("section:has(#ml-coverage)")).to_contain_text(built)
    await expect(page.locator(".ml-provenance")).to_contain_text(f"Report built {built}")
    alerts = (await api(page, base, "alerts?status=active&limit=6"))["items"]
    area = page.locator("section:has(#ml-individual)")
    # Alerts newer than the report have no explanation, and the page must say so.
    found = [await api(page, base, f"ml/explanations/{quote(item['event_id'])}") for item in alerts]
    buttons = area.get_by_role("list", name="Recent alerts").get_by_role("button")
    for index, item in enumerate(found):
        if item["state"] != "AVAILABLE":
            await buttons.nth(index).click()
            await expect(area).to_contain_text("Explanation unavailable")
            await expect(area.locator("[data-contribution]")).to_have_count(0)
    index = next(index for index, item in enumerate(found) if item["state"] == "AVAILABLE")
    await buttons.nth(index).click()
    await contributions(area, found[index])
    await fits(page, "explainability")
    await shot(page, folder, "explainability")


async def explained(page, base, items):
    """The newest event that is not newer than the report."""
    for item in items:
        if (await api(page, base, f"ml/explanations/{quote(item['event_id'])}"))["state"] == "AVAILABLE":
            return item
    raise AssertionError("No event has an explanation")


async def contributions(area, found):
    assert found["state"] == "AVAILABLE"
    output = area.locator("[data-raw]")
    await expect(output).to_have_attribute("data-raw", re.compile(re.escape(str(found["raw_output"])[:12])))
    shown = {c["feature"]: c["contribution"] for c in found["contributions"] if abs(c["contribution"]) >= 0.0005}
    await expect(area.locator("[data-contribution]")).to_have_count(len(shown))
    for feature, value in shown.items():
        row = area.locator(f'[data-contribution="{feature}"]')
        assert abs(float(await row.get_attribute("data-value")) - value) < 1e-12
    await expect(area).to_contain_text("Contributions do not add up to the score")


async def links(page, base, folder):
    """From a repayment investigation to the documentation and back."""
    events = await api(page, base, "investigation/events?operation=LOAN_REPAID&severity=CRITICAL&limit=20")
    event = await explained(page, base, events["items"])
    address = f"/investigation/{quote(event['event_id'], safe='')}?revision={event['revision']}"
    await page.goto(base + address)
    for name, path, heading in (
        ("See the live differences", "/shift#ml-repayments", "Known limitation: live repayments"),
        ("Model documentation", "", "Deployed model"),
        ("How the score is calibrated", "#ml-calibration", "How to read the score"),
    ):
        await page.get_by_role("link", name=name).click()
        await expect(page).to_have_url(base + ML + path)
        await expect(page.get_by_role("heading", name=heading, exact=True)).to_be_in_viewport(timeout=15000)
        await page.get_by_role("link", name="Back to the investigation").click()
        await expect(page).to_have_url(base + address)
    await page.goto(f"{base}{address}&section=features")
    area = page.locator("section:has(#inv-contributions)")
    await expect(area).to_be_visible(timeout=15000)
    await contributions(area, await api(page, base, f"ml/explanations/{quote(event['event_id'])}"))
    await shot(page, folder, "investigation-explanation")
    for name, heading in (
        ("Feature definitions and training distributions", "Model inputs"),
        ("Live differences for this operation", "Where live inputs differ"),
        ("Method", "How event explanations are checked"),
    ):
        await page.get_by_role("link", name=name, exact=True).click()
        await expect(page.get_by_role("heading", name=heading, exact=True)).to_be_in_viewport(timeout=15000)
        await page.go_back()
        await expect(area).to_be_visible(timeout=15000)
    await page.goto(base + ML + "/explainability")
    await page.get_by_role("link", name="Open this event in the Investigation Center").click()
    await expect(page.locator("section:has(#inv-features)")).to_be_visible(timeout=15000)


async def states(page, base, folder):
    """Simulated responses only."""

    async def answer(pattern, status, body):
        async def handle(route):
            await route.fulfill(status=status, content_type="application/json", body=json.dumps(body))
        await page.route(pattern, handle)

    reports = re.compile(r"/api/ml/")
    await answer(reports, 503, {"detail": "The evaluation report has not been built"})
    for path, _ in VIEWS.values():
        await page.goto(base + ML + path)
        await expect(page.get_by_text("The evaluation report has not been built").first).to_be_visible(timeout=15000)
        await expect(page.locator(".ml-table")).to_have_count(0)
    await shot(page, folder, "state-unavailable", full=False)
    await page.unroute(reports)

    held = asyncio.Event()

    async def wait(route):
        await held.wait()
        await route.continue_()

    await page.route(reports, wait)
    await page.goto(base + ML + "/evaluation")
    await expect(page.get_by_role("status", name="Loading evaluation results")).to_be_visible(timeout=15000)
    held.set()
    await expect(page.get_by_role("heading", name="Confusion matrix")).to_be_visible(timeout=15000)
    await page.unroute(reports)

    # An empty live database is not zero percent.
    data = await api(page, base, "ml/shift")
    for item in data["operations"].values():
        item.update(events=0, severities={}, scores=[0] * 20)
    for item in data["comparisons"]:
        empty = {"count": 0, "missing": 0, "quantiles": None}
        item["live"] |= empty | ({"histogram": [0] * len(item["live"]["histogram"])} if item["live"]["histogram"] else {"true": 0})
        item["distance"] = None
    data |= {"events": 0, "first_block_time": None, "last_block_time": None}
    await answer(re.compile("/api/ml/shift"), 200, data)
    await page.goto(base + ML + "/shift")
    await expect(page.get_by_text("No live repayment has been scored.")).to_be_visible(timeout=15000)
    await expect(page.locator('section:has(#ml-rates) [data-severity="NORMAL"]').first).to_have_text("—")
    await expect(page.get_by_text("No live values are recorded for this input and operation.")).to_be_visible()

    # A new prediction without an explanation is counted as uncovered.
    data = await api(page, base, "ml/coverage")
    data |= {"predictions": data["predictions"] + 1, "not_explained": 1, "first_not_explained_at": "2026-12-24T10:00:00Z"}
    await answer(re.compile("/api/ml/coverage"), 200, data)
    await page.goto(base + ML + "/explainability")
    area = page.locator("section:has(#ml-coverage)")
    await expect(area).to_contain_text("1 prediction has no explanation. The first was scored 2026-12-24 10:00:00 UTC", timeout=15000)

    # A failed live check is an exception, never a pass. The offline part still works alone.
    data = await api(page, base, "ml/quality")
    data["checks"][3]["passed"] -= 2
    await answer(re.compile("/api/ml/quality"), 200, data)
    await page.goto(base + ML + "/data-quality")
    changed = page.locator('[data-check="schema"][data-state="exceptions"]')
    await expect(changed).to_contain_text("2 exceptions", timeout=15000)
    await answer(re.compile("/api/ml/quality"), 503, {"detail": "PostgreSQL is unavailable"})
    await page.goto(base + ML + "/data-quality")
    await expect(page.get_by_text("PostgreSQL is unavailable")).to_be_visible(timeout=15000)
    await expect(page.locator('[data-dataset="test"]')).to_be_visible()

    await answer(re.compile("/api/ml/explanations/"), 200, {
        "schema_version": 1, "event_id": "x", "revision": 0, "model_version": "m", "state": "NOT_COMPUTED",
        "generated_at": "2026-12-23T00:00:00Z", "background": None, "raw_output": None, "raw_cutoffs": None, "contributions": None,
    })
    await page.goto(base + ML + "/explainability")
    await expect(page.get_by_text("Explanation unavailable. None has been computed")).to_be_visible(timeout=15000)
    await expect(page.locator("[data-contribution]")).to_have_count(0)
    await page.goto(base + ML + "/nothing")
    await expect(page.get_by_text("This page does not exist.")).to_be_visible(timeout=15000)


async def mobile(page, base, folder):
    await page.set_viewport_size({"width": 390, "height": 844})
    for name in VIEWS:
        await open_view(page, base, name)
        await asyncio.sleep(0.5)
        await fits(page, name)
        await shot(page, folder, f"mobile-{name}")


PARTS = (overview, evaluation, quality, shift, explainability, links, states, mobile)


async def main(base, folder, only):
    folder.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        for part in PARTS:
            if only and part.__name__ not in only:
                continue
            context = await browser.new_context(viewport={"width": 1440, "height": 900})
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
    parser.add_argument("--screenshots", type=Path, default=Path("data/frontend/phase6.6"))
    parser.add_argument("--only", nargs="+", choices=[part.__name__ for part in PARTS])
    args = parser.parse_args()
    asyncio.run(main(args.url.rstrip("/"), args.screenshots, args.only))
