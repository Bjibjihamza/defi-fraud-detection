"""Exercise the five monitoring pages using Playwright and the live local deployment."""

import argparse
import json
import re
from pathlib import Path
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright


def open_page(page, name, mobile=False):
    if mobile:
        page.get_by_role("button", name="Expand sidebar").click()
    page.get_by_role("link", name=name, exact=True).click()
    expect(page.get_by_role("heading", name=name, exact=True)).to_be_visible()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dashboard", default="http://127.0.0.1:8501")
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--evidence", type=Path, default=Path("data/evidence"))
    parser.add_argument(
        "--launch",
        action="store_true",
        help="Launch one high-value simulation on local Anvil",
    )
    args = parser.parse_args()
    with urlopen(
        args.api + "/proofs?status=CONFIRMED&limit=20", timeout=10
    ) as response:
        records = json.load(response)["items"]
    with urlopen(
        args.api + "/alerts?severity=CRITICAL&limit=1", timeout=10
    ) as response:
        critical_count = json.load(response)["total"]
    proof = next(
        row
        for row in records
        if (args.evidence / f"{row['alert_id'][2:]}.json").is_file()
    )
    original = (args.evidence / f"{proof['alert_id'][2:]}.json").read_bytes()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.set_default_timeout(15000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(args.dashboard)
        expect(page.get_by_role("heading", name="Overview")).to_be_visible()
        expect(page.get_by_text("Local Anvil", exact=False).first).to_be_visible()
        expect(page.get_by_test_id("stPlotlyChart")).to_have_count(2)
        expect(page.get_by_text("Canonical predictions", exact=True)).to_be_visible()
        expect(page.get_by_role("heading", name="Infrastructure")).to_be_visible()
        open_page(page, "Transactions")
        page.get_by_role("button", name="Next").click()
        expect(page.get_by_text(re.compile(r"16–\d+ of \d+"))).to_be_visible()
        page.get_by_role("button", name="Previous").click()
        page.get_by_role("textbox", name="Transaction hash").fill(
            proof["original_tx_hash"]
        )
        page.get_by_role("textbox", name="Transaction hash").press("Enter")
        expect(page.get_by_text(re.compile(r"1–1 of 1"))).to_be_visible()
        page.get_by_role("combobox", name="Inspect transaction").click()
        page.get_by_role("option").first.click()
        expect(page.get_by_role("heading", name="Prediction history")).to_be_visible()

        open_page(page, "Fraud Alerts")
        page.get_by_role("combobox", name="Severity").click()
        page.get_by_role("option", name="Critical", exact=True).click()
        expect(
            page.get_by_text(re.compile(rf"1–\d+ of {critical_count}$"))
        ).to_be_visible()
        page.get_by_role("combobox", name="Inspect alert").click()
        page.get_by_role("option").first.click()
        expect(page.get_by_role("heading", name="Alert detail")).to_be_visible()

        open_page(page, "Blockchain Audit")
        page.get_by_role("combobox", name="Inspect proof").click()
        page.get_by_role("option").first.click()
        expect(page.get_by_text("SHA-256 fingerprint", exact=True)).to_be_visible()
        alert_input = page.get_by_role("textbox", name="Alert ID")
        alert_input.fill(proof["alert_id"])
        for content, message in (
            (original, "Evidence matches the on-chain digest."),
            (original + b" ", "Evidence does not match the on-chain proof."),
        ):
            page.locator("input[type=file]").set_input_files(
                {
                    "name": "evidence.json",
                    "mimeType": "application/json",
                    "buffer": content,
                }
            )
            page.get_by_role("button", name="Verify file").click()
            expect(page.get_by_text(message, exact=True)).to_be_visible()

        open_page(page, "Simulation")
        expect(page.get_by_role("button", name="Launch simulation")).to_be_enabled()
        if args.launch:
            page.get_by_role("combobox", name="Scenario").click()
            page.get_by_role("option", name="High-value payments").click()
            page.get_by_role("button", name="Launch simulation").click()
            expect(
                page.get_by_text("Succeeded · 3 of 3 receipts", exact=True)
            ).to_be_visible(timeout=90000)
            expect(page.get_by_text("Scored events", exact=True)).to_be_visible()
            expect(
                page.get_by_test_id("stMetric").filter(has_text="Scored events")
            ).to_contain_text("3", timeout=90000)
            run = page.get_by_text(re.compile(r"^Run [0-9a-f-]{36}"))
            print(run.inner_text())
        assert not errors, errors

        mobile = browser.new_page(
            viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True
        )
        mobile.goto(args.dashboard)
        expect(mobile.get_by_role("heading", name="Overview")).to_be_visible()
        expect(mobile.get_by_test_id("stPlotlyChart")).to_have_count(2)
        assert mobile.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
            "mobile page overflows"
        )
        open_page(mobile, "Transactions", mobile=True)
        assert mobile.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
            "mobile page overflows"
        )
        browser.close()
    print(
        "Verified all five dashboard pages, filters, pagination, detail panels, uploads, and mobile navigation."
    )


if __name__ == "__main__":
    main()
