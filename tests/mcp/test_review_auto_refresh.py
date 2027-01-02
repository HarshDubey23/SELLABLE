"""Browser tests for merchant review queue auto-refresh and focus preservation."""

import os
import re
from pathlib import Path

import pytest

pw = pytest.importorskip("playwright.sync_api")

REVIEW_HTML = (Path(__file__).resolve().parents[2] / "mcp_server" / "review.html").read_text(
    encoding="utf-8"
)


def _proposal(order_id: str, name: str, sku: str, amount: int) -> dict:
    return {
        "id": order_id,
        "state": "PENDING",
        "amount": amount,
        "mission": "stationery",
        "expires": 1_900_000_000,
        "items": [{"qty": 1, "name": name, "sku": sku}],
    }


def test_review_auto_refreshes_without_stealing_button_focus():
    reviews: list[dict] = []
    review_calls = 0

    def respond(route):
        nonlocal review_calls
        request = route.request
        if request.url == "http://localhost/review":
            return route.fulfill(content_type="text/html", body=REVIEW_HTML)
        if request.url == "http://localhost/reviews":
            review_calls += 1
            return route.fulfill(json={"audit": {"ok": True}, "orders": [], "reviews": reviews})
        return route.abort()

    with pw.sync_playwright() as p:
        browser = p.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
        page = browser.new_page()
        page.set_default_timeout(10000)
        page.route("**/*", respond)
        page.goto("http://localhost/review")

        # Unlock the queue while it is empty.
        page.fill("#key", "test-review-token")
        page.click("form button")
        pw.expect(page.locator("#queue")).to_contain_text("No proposals yet.")
        initial_status = page.locator("#status").text_content()

        # When queue is unchanged on auto-poll, status text is not rewritten to re-announce.
        page.wait_for_timeout(3300)
        assert review_calls >= 2
        assert page.locator("#status").text_content() == initial_status

        # A new proposal arrives -> appears automatically without pressing Refresh.
        reviews.append(_proposal("ord-1", "Gel Pen", "PEN-1", 5000))
        approve_first = page.get_by_role("button", name=re.compile(r"Approve once: 1 × Gel Pen, .*50\.00, order ord-1"))
        pw.expect(approve_first).to_be_visible(timeout=6000)

        # Focus the Approve button on ord-1; when ord-2 arrives, focus must remain on ord-1's button.
        approve_first.focus()
        reviews.append(_proposal("ord-2", "Notebook", "NB-1", 12000))
        approve_second = page.get_by_role("button", name=re.compile(r"Approve once: 1 × Notebook, .*120\.00, order ord-2"))
        pw.expect(approve_second).to_be_visible(timeout=6000)
        active_label = page.evaluate("document.activeElement?.getAttribute('aria-label') || ''")
        assert active_label.startswith("Approve once: 1 × Gel Pen,") and active_label.endswith("order ord-1")

        browser.close()
