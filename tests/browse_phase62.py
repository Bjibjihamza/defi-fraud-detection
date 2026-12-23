"""Verify Transaction Lab workflows in desktop and mobile Chromium."""

import argparse
import asyncio
import json
import math
import time
from pathlib import Path

from playwright.async_api import async_playwright, expect

from tests.verify_phase62 import report


async def settled(request, base, run_id):
    """Wait for persisted predictions and, for critical scores, confirmed proofs."""
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        run = await (await request.get(f"{base}/api/lab/runs/{run_id}")).json()
        if run["status"] == "FAILED" or (
            run["status"] == "SUCCEEDED"
            and all(
                step["prediction"]
                and step["stages"]["proof"]["state"] in ("COMPLETE", "NOT_APPLICABLE")
                for step in run["steps"]
            )
        ):
            return run
        await asyncio.sleep(0.5)
    raise AssertionError(f"Run did not settle: {run}")


async def launch_operations(context, lab, base, roster):
    """Drive every Lab operation through the form controls and return the API records."""
    manual = lab.get_by_role("region", name="Manual operation")
    builder = lab.get_by_role("region", name="Scenario Builder")
    tracker = lab.get_by_role("region", name="Execution tracker")
    wallets = lab.get_by_role("region", name="Wallet Explorer")
    operation = manual.get_by_role("combobox", name="Operation", exact=True)
    amount = manual.get_by_label("Amount (DUSD)")
    submit = manual.get_by_role("button", name="Submit operation")
    posts = []
    lab.on(
        "request",
        lambda request: posts.append(request.url) if request.method == "POST" else None,
    )
    runs = []

    async def execute(button, *, clicks=1, failure=None):
        await expect(button).to_be_enabled(timeout=15000)
        await asyncio.sleep(2)  # The API accepts one new job every two seconds.
        sent = len(posts)
        async with lab.expect_response(
            lambda response: (
                response.url.endswith("/api/lab/runs")
                and response.request.method == "POST"
            )
        ) as submission:
            await button.evaluate(
                "(button, clicks) => { while (clicks--) button.click(); }", clicks
            )
        response = await submission.value
        assert response.status == 202, await response.text()
        run = await settled(
            context.request, base, (await response.json())["run_id"]
        )
        assert len(posts) == sent + 1, "A repeated click sent another submission"
        if failure:
            assert run["status"] == "FAILED" and failure in run["error"], run
            assert run["steps"][0]["tx_hash"] is None
            await expect(tracker).to_contain_text(failure, timeout=10000)
        else:
            assert run["successful"] == run["planned_transactions"], run
            await expect(tracker).to_contain_text(
                f"{run['successful']} successful", timeout=10000
            )
            score = run["steps"][0]["prediction"]
            await expect(tracker.locator(".lab-score")).to_contain_text(
                score["severity"].title(), timeout=10000
            )
            await expect(tracker.locator(".lab-score strong")).to_have_text(
                f"{math.floor(score['risk_score'] * 10 + 1e-9) / 10:.1f}"
            )
        runs.append(run)
        return run

    await operation.select_option("PAYMENT")
    await manual.get_by_role("combobox", name="Recipient").select_option(
        roster["wallets"][3]["address"]
    )
    await amount.fill("abc")
    await submit.click()
    assert not await amount.evaluate("input => input.validity.valid") and not posts
    await amount.fill("0")
    await submit.click()
    await expect(lab.get_by_role("alert")).to_contain_text("Amount must be positive")
    posts.clear()

    await amount.fill("2.625")
    await execute(submit, clicks=2)
    await amount.fill("100000000")
    await execute(submit, failure="insufficient DUSD")

    await operation.select_option("LOAN_ISSUED")
    await amount.fill("40.5")
    loan = (await execute(submit))["steps"][0]["loan_id"]
    await expect(tracker.locator(".lab-insight")).to_contain_text(f"#{loan}")
    await expect(wallets).to_contain_text(f"Loan #{loan}", timeout=15000)

    await operation.select_option("LOAN_REPAID")
    active = manual.get_by_role("combobox", name="Active loan")
    await active.select_option(loan)
    await amount.fill("15.25")
    await execute(submit)
    await expect(active.locator(f'option[value="{loan}"]')).to_contain_text(
        "25.25 DUSD due", timeout=15000
    )
    await manual.get_by_role("button", name="Use outstanding amount").click()
    await expect(amount).to_have_value("25.25")
    await execute(submit)
    await expect(wallets.get_by_text(f"Loan #{loan}", exact=True)).to_have_count(
        0, timeout=15000
    )

    for name in ("Payment bursts", "Unusual loan activity"):
        await builder.get_by_label(name).check()
    await builder.get_by_label("Normal payments").uncheck()
    await builder.get_by_label("Seed").fill("511")
    await builder.get_by_label("Block interval (%)").fill("110")
    await builder.get_by_label("Wall delay (ms)").fill("200")
    await expect(
        builder.get_by_text("6 planned transactions", exact=False)
    ).to_be_visible()
    campaign = await execute(
        builder.get_by_role("button", name="Launch campaign")
    )
    assert campaign["request"]["scenarios"] == ["S3", "S6"]
    assert campaign["request"]["seed"] == 511
    await expect(tracker).to_contain_text("Seed 511 · interval 110% · wall delay 200 ms")
    # Repaying the only selected loan leaves the manual form without a target.
    await expect(submit).to_be_disabled()
    await operation.select_option("PAYMENT")
    await expect(submit).to_be_enabled(timeout=15000)

    await builder.get_by_label("Normal payments").check()
    for name in ("Payment bursts", "Unusual loan activity"):
        await builder.get_by_label(name).uncheck()
    return runs


async def exercise(base, output, launch):
    async with async_playwright() as play:
        browser = await play.chromium.launch()
        desktop = await browser.new_context(
            viewport={"width": 1440, "height": 1100},
            permissions=["clipboard-read", "clipboard-write"],
            reduced_motion="reduce",
        )
        overview = await desktop.new_page()
        await overview.goto(base)
        total = overview.locator('[data-metric="transactions"] .metric-value')
        snapshot = await (await desktop.request.get(f"{base}/api/metrics")).json()
        await expect(total).to_have_text(f"{snapshot['transactions']:,}")

        lab = await desktop.new_page()
        errors = []
        lab.on("pageerror", lambda error: errors.append(str(error)))
        await lab.goto(f"{base}/transaction-lab")
        wallets = lab.get_by_role("region", name="Wallet Explorer")
        await expect(wallets).to_contain_text("actor-01")
        await expect(wallets).to_contain_text("Native balance")
        roster = await (await desktop.request.get(f"{base}/api/lab/wallets")).json()
        actor = roster["wallets"][0]["address"]
        await wallets.get_by_role(
            "button", name=f"Copy wallet address {actor}", exact=True
        ).click()
        assert await lab.evaluate("navigator.clipboard.readText()") == actor
        await wallets.get_by_text("Deployed contracts").click()
        await expect(wallets.get_by_text("AuditRegistry", exact=True)).to_be_visible()
        await wallets.get_by_text("Deployed contracts").click()

        manual = lab.get_by_role("region", name="Manual operation")
        await manual.get_by_role(
            "combobox", name="Operation", exact=True
        ).select_option("LOAN_REPAID")
        await expect(manual.get_by_role("combobox", name="Active loan")).to_be_visible()
        await manual.get_by_role(
            "combobox", name="Operation", exact=True
        ).select_option("PAYMENT")
        await manual.get_by_role("combobox", name="Recipient").select_option(
            roster["wallets"][3]["address"]
        )
        await manual.get_by_label("Amount (DUSD)").fill("2.625")

        if launch:
            runs = await launch_operations(desktop, lab, base, roster)
            final = await (await desktop.request.get(f"{base}/api/metrics")).json()
            await expect(total).to_have_text(f"{final['transactions']:,}", timeout=30000)
            (output / "browser-acceptance.json").write_text(
                json.dumps(report(snapshot, final, runs), indent=2) + "\n"
            )

        builder = lab.get_by_role("region", name="Scenario Builder")
        await builder.get_by_label("New recipients").check()
        await expect(
            builder.get_by_text("6 planned transactions", exact=False)
        ).to_be_visible()
        await builder.get_by_label("New recipients").uncheck()

        recent = lab.get_by_role("region", name="Recent runs")
        mixed = recent.get_by_role(
            "button", name="Payment bursts + Unusual loan activity", exact=False
        )
        await mixed.first.click()
        tracker = lab.get_by_role("region", name="Execution tracker")
        await expect(tracker).to_contain_text("6 successful")
        await expect(
            tracker.get_by_role("region", name="Execution results").get_by_role("row")
        ).to_have_count(7)
        await expect(
            tracker.get_by_role("heading", name="Transaction lifecycle")
        ).to_be_visible()
        critical = tracker.get_by_role("row").filter(has_text="Critical").first
        # Scores depend on chain history. Only a critical step has a proof to display.
        if await critical.count():
            await critical.get_by_role("button").first.click()
            await expect(tracker.locator(".lab-insight")).to_contain_text("Anchor confirmed")
            await expect(
                tracker.locator(".lab-timeline").get_by_text("Complete", exact=True)
            ).to_have_count(8)
        await lab.evaluate("document.fonts.ready")
        await lab.evaluate("window.scrollTo(0,0)")
        await lab.screenshot(
            path=output / "transaction-lab-desktop.png", full_page=True
        )
        await tracker.screenshot(path=output / "transaction-lab-lifecycle.png")
        assert not errors, errors

        phone = await browser.new_page(
            viewport={"width": 390, "height": 900}, is_mobile=True, has_touch=True
        )
        await phone.goto(lab.url)
        await expect(
            phone.get_by_role("heading", name="Transaction Lab", exact=False)
        ).to_be_visible()
        await expect(
            phone.get_by_role("region", name="Wallet Explorer")
        ).to_contain_text("actor-01")
        await expect(
            phone.get_by_role("region", name="Wallet transactions")
        ).to_be_visible()
        phone_tracker = phone.get_by_role("region", name="Execution tracker")
        await expect(phone_tracker).to_contain_text("6 successful")
        # innerWidth grows with overflowing content on mobile, so compare the viewport.
        width = await phone.evaluate("document.documentElement.scrollWidth")
        assert width <= 390, f"Mobile page overflows to {width}px"
        critical = phone_tracker.get_by_role("row").filter(has_text="Critical").first
        if await critical.count():
            await critical.get_by_role("button").first.click()
        await phone.evaluate("document.activeElement.blur(); window.scrollTo(0,0)")
        await phone.screenshot(
            path=output / "transaction-lab-mobile.png", full_page=True
        )
        await phone_tracker.screenshot(
            path=output / "transaction-lab-mobile-lifecycle.png"
        )
        await browser.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:3000")
    parser.add_argument("--output", type=Path, default=Path("data/frontend/phase6.2"))
    parser.add_argument(
        "--launch",
        action="store_true",
        help="Submit real local payments, loans, repayments and a campaign.",
    )
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    asyncio.run(exercise(args.url, args.output, args.launch))
    print("Transaction Lab browser checks passed")


if __name__ == "__main__":
    main()
