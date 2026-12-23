"""Exercise the DeFi Sentinel UI with Chromium and the running local backend."""

import argparse
import asyncio
from pathlib import Path
from urllib.parse import urlsplit

from playwright.async_api import async_playwright, expect

ROUTES = {
    "/": "Live Overview",
    "/transaction-lab": "DeFi Transaction Lab",
    "/transaction-network": "Live Transaction Network",
    "/investigation": "Investigation Center",
    "/blockchain-audit": "Blockchain Audit",
    "/ml-data-quality": "Machine Learning & Data Quality",
    "/infrastructure": "Infrastructure Monitoring",
}


async def exercise(url, screenshot_dir):
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        desktop = await browser.new_context(
            viewport={"width": 1440, "height": 1120},
            permissions=["clipboard-read", "clipboard-write"],
            reduced_motion="reduce",
        )
        page = await desktop.new_page()
        errors = []
        requests = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda request: requests.append(request.url))
        await page.goto(url)
        await expect(page.get_by_role("heading", name="Live Overview")).to_be_visible()
        metrics = await (await desktop.request.get(f"{url}/api/metrics")).json()

        async def check_totals():
            labels = ("transactions", "predictions", "alerts", "confirmed_proofs")
            for label in labels:
                await expect(
                    page.locator(f'[data-metric="{label}"] .metric-value')
                ).to_have_text(f"{metrics[label]:,}")

        await check_totals()
        await expect(
            page.get_by_role("button", name="Open navigation")
        ).not_to_be_visible()
        await expect(
            page.get_by_role("region", name="Active blockchain network")
        ).to_contain_text(str(metrics["network"]["chain_id"]))
        await expect(
            page.get_by_role("region", name="Infrastructure status")
        ).to_contain_text("Apache Kafka")
        await expect(
            page.get_by_role("img", name="Score distribution", exact=False)
        ).to_be_visible()
        graph = page.get_by_role(
            "group", name="Transactions by operation over the latest 48 indexed hours"
        )
        await expect(graph.locator(".recharts-bar-rectangle").first).to_be_visible()
        await page.get_by_role("button", name="24h", exact=True).click()
        await expect(
            page.get_by_role("button", name="24h", exact=True)
        ).to_have_attribute("aria-pressed", "true")
        await page.get_by_role("button", name="48h", exact=True).click()

        tx = (
            await (await desktop.request.get(f"{url}/api/transactions?limit=1")).json()
        )["items"][0]
        proof = (
            await (
                await desktop.request.get(
                    f"{url}/api/proofs?scope=canonical&status=CONFIRMED&limit=1"
                )
            ).json()
        )["items"][0]
        copy = page.get_by_role(
            "button", name=f"Copy transaction hash {tx['tx_hash']}", exact=True
        )
        await expect(
            page.get_by_role(
                "button",
                name=f"Copy anchoring transaction hash {proof['anchor_tx_hash']}",
                exact=True,
            )
        ).to_be_visible()
        await expect(page.get_by_role("region", name="Recent alerts")).to_contain_text(
            "UTC"
        )
        await page.evaluate("document.fonts.ready")
        await page.evaluate("window.scrollTo(0, 0)")
        await page.screenshot(
            path=screenshot_dir / "sentinel-desktop.png", full_page=True
        )
        await copy.click()
        assert await page.evaluate("navigator.clipboard.readText()") == tx["tx_hash"]
        async with page.expect_request("**/api/metrics", timeout=16_000):
            pass

        for path, title in list(ROUTES.items())[1:]:
            await (
                page.get_by_role("navigation", name="Primary navigation")
                .get_by_role("link", name=title, exact=True)
                .click()
            )
            await expect(page).to_have_url(f"{url}{path}")
            await expect(
                page.get_by_role("heading", name=title, exact=True)
            ).to_be_visible()
            if path == "/transaction-lab":
                await expect(
                    page.get_by_role("heading", name="Wallet Explorer")
                ).to_be_visible()
            elif path == "/transaction-network":
                await expect(
                    page.get_by_role("region", name="Network filters")
                ).to_be_visible()
            elif path == "/investigation":
                await expect(
                    page.get_by_role("region", name="Investigation filters")
                ).to_be_visible()
            elif path == "/blockchain-audit":
                await expect(
                    page.get_by_role("heading", name="Audit performance")
                ).to_be_visible()
            elif path == "/ml-data-quality":
                await expect(
                    page.get_by_role("heading", name="Deployed model")
                ).to_be_visible()
            elif path == "/infrastructure":
                await expect(
                    page.get_by_role("group", name="Infrastructure graph")
                ).to_be_visible()
            else:
                raise AssertionError(f"No check for {path}")
            response = await page.goto(f"{url}{path}")
            assert response and response.ok, path
            await expect(
                page.get_by_role("heading", name=title, exact=True)
            ).to_be_visible()

        await page.goto(f"{url}/unknown-route")
        await expect(page.get_by_role("heading", name="Page not found")).to_be_visible()
        await page.get_by_role("link", name="Back to Live Overview").click()
        await check_totals()
        assert {urlsplit(request).netloc for request in requests} <= {
            urlsplit(url).netloc
        }
        assert not errors, errors

        async def fail(route):
            await route.fulfill(status=503, json={"detail": "Unavailable"})

        await page.route("**/api/**", fail)
        await page.get_by_role("button", name="Refresh", exact=True).click()
        await expect(page.get_by_role("alert")).to_contain_text("unavailable")
        await check_totals()
        await expect(
            page.get_by_text("Showing last available data.").first
        ).to_be_visible()
        await page.unroute("**/api/**", fail)
        await page.get_by_role("button", name="Refresh", exact=True).click()
        await expect(page.get_by_role("alert")).to_have_count(0)
        await check_totals()

        unavailable = await desktop.new_page()
        await unavailable.route("**/api/**", fail)
        await unavailable.goto(url)
        await expect(unavailable.get_by_role("alert")).to_contain_text("unavailable")
        await expect(
            unavailable.locator('[data-metric="predictions"] .metric-value')
        ).to_have_text("—")
        await unavailable.close()

        # Hold real requests until the browser has rendered its initial loading state.
        loading_page = await desktop.new_page()
        gate = asyncio.Event()

        async def delay(route):
            await gate.wait()
            await route.continue_()

        await loading_page.route("**/api/**", delay)
        await loading_page.goto(url)
        await expect(
            loading_page.get_by_role("status", name="Loading recent transactions")
        ).to_be_visible()
        gate.set()
        await expect(
            loading_page.get_by_role(
                "button", name=f"Copy transaction hash {tx['tx_hash']}"
            )
        ).to_be_visible()
        await loading_page.close()

        empty = await desktop.new_page()

        async def empty_lists(route):
            await route.fulfill(
                json={
                    "schema_version": 1,
                    "items": [],
                    "total": 0,
                    "limit": 6,
                    "offset": 0,
                }
            )

        await empty.route("**/api/transactions?**", empty_lists)
        await empty.goto(url)
        await expect(
            empty.get_by_text("No canonical transactions were found.")
        ).to_be_visible()
        await empty.close()

        mobile = await browser.new_context(
            viewport={"width": 390, "height": 900},
            is_mobile=True,
            has_touch=True,
            reduced_motion="reduce",
        )
        phone = await mobile.new_page()
        await phone.goto(url)
        await expect(phone.get_by_role("heading", name="Live Overview")).to_be_visible()
        await expect(
            phone.get_by_role("img", name="Score distribution", exact=False)
        ).to_be_visible()
        assert await phone.evaluate(
            "document.documentElement.scrollWidth <= innerWidth"
        )
        await phone.evaluate("document.fonts.ready")
        await phone.screenshot(
            path=screenshot_dir / "sentinel-mobile.png", full_page=True
        )
        await phone.get_by_role("button", name="Open navigation").click()
        drawer = phone.get_by_role("dialog", name="DeFi Sentinel navigation")
        await expect(drawer).to_be_visible()
        await drawer.get_by_role("link", name="DeFi Transaction Lab").click()
        await expect(drawer).not_to_be_visible()
        await expect(
            phone.get_by_role("heading", name="DeFi Transaction Lab", exact=True)
        ).to_be_visible()
        assert await phone.evaluate(
            "document.documentElement.scrollWidth <= innerWidth"
        )
        await browser.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:3000")
    parser.add_argument(
        "--screenshots", type=Path, default=Path("data/frontend/phase6.1")
    )
    args = parser.parse_args()
    args.screenshots.mkdir(parents=True, exist_ok=True)
    asyncio.run(exercise(args.url.rstrip("/"), args.screenshots))
    print("Sentinel browser checks passed. Screenshots saved in", args.screenshots)


if __name__ == "__main__":
    main()
