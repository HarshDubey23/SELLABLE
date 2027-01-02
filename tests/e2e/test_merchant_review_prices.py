"""The merchant review page prints each line's unit price and line total."""
import json
import os
from pathlib import Path

import pytest

pw = pytest.importorskip("playwright.sync_api")

PAGE = (Path(__file__).resolve().parents[2] / "mcp_server" / "review.html").read_text(
    encoding="utf-8"
)

REVIEWS = {
    "reviews": [
        {
            "id": "ap-1",
            "state": "PENDING",
            "items": [
                {"sku": "PAD-21", "name": "Grid notebook", "qty": 2,
                 "unit_paise": 27500, "line_paise": 55000},
                {"sku": "PEN-3", "name": "Gel pen", "qty": 1,
                 "unit_paise": 4000, "line_paise": 4000},
            ],
            "amount": 59000,
            "mission": "m-1",
            "expires": 1790000000,
        }
    ],
    "orders": [],
    "audit": {"ok": True},
}


def test_review_page_prints_the_price_of_each_line():
    with pw.sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
        page = browser.new_page()
        page.set_default_timeout(4500)

        try:
            page.route(
                "http://localhost:8765/",
                lambda route: route.fulfill(status=200, content_type="text/html", body=PAGE),
            )
            page.route(
                "**/reviews",
                lambda route: route.fulfill(
                    status=200, content_type="application/json", body=json.dumps(REVIEWS)
                ),
            )
            page.goto("http://localhost:8765/")
            page.locator("#key").fill("b" * 32)
            page.locator("form button").click()

            lines = page.locator("#queue article li")
            pw.expect(lines.nth(0)).to_have_text(
                "2 × Grid notebook (PAD-21) · ₹275.00 each · ₹550.00"
            )
            pw.expect(lines.nth(1)).to_have_text("1 × Gel pen (PEN-3) · ₹40.00 each · ₹40.00")
            pw.expect(page.locator("#queue article strong")).to_have_text("₹590.00")
        finally:
            browser.close()
