"""Browser checks against the real sandbox transport with no payment credentials."""
import json
import os
import threading

import pytest

from mcp_server.http_server import Handler, ThreadingHTTPServer, landing

pw = pytest.importorskip("playwright.sync_api")


def test_checkout_studio(tmp_path):
    class Sandbox(Handler):
        sandbox = True
        token = ""
        origins = ("*",)

    with ThreadingHTTPServer(("127.0.0.1", 0), Sandbox) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with pw.sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
                page = browser.new_page()
                page.goto(f"http://127.0.0.1:{server.server_port}/#studio")
                for index, marker in enumerate(("R2_FORBIDDEN", "R1_BUDGET", "REFUSED")):
                    if index:
                        page.locator("#nextScene").click()
                    page.locator("#photoTest").click()
                    pw.expect(page.locator("#events")).to_contain_text(marker)
                    pw.expect(page.locator("#photoTest")).to_be_enabled()
                page.locator("#previous").click()
                pw.expect(page.locator("#figure")).to_have_text("02 / 03")
                for plan, orders, attempts, marker in [
                    ("retry", "1 order", "2 attempts", "REFUSED"),
                    ("budget", "0 orders", "0 attempts", "R1_BUDGET"),
                    ("scope", "0 orders", "0 attempts", "R2_FORBIDDEN"),
                ]:
                    page.locator(f"[data-plan={plan}]").click()
                    page.locator("#runOrder").click()
                    pw.expect(page.locator("#conclusion")).to_contain_text(attempts)
                    pw.expect(page.locator("#conclusion")).to_contain_text(orders)
                    pw.expect(page.locator("#events")).to_contain_text(marker)
                    assert "approval_id" not in page.locator("#events").inner_text() or (
                        '"approval_id": "[redacted]"' in page.locator("#events").inner_text()
                    )
                    with page.expect_download() as download:
                        page.locator("#saveResult").click()
                    path = tmp_path / f"checkout-result-{plan}.json"
                    download.value.save_as(path)
                    result = json.loads(path.read_text(encoding="utf-8"))
                    assert result["orders"] == (1 if plan == "retry" else 0)
                    assert result["attempts"] == (2 if plan == "retry" else 0)
                with page.expect_download() as download:
                    page.locator("#getBuyer").click()
                download.value.save_as(tmp_path / "buyer.py")
                assert '"sku": "CHG-001"' in (tmp_path / "buyer.py").read_text(encoding="utf-8")
                page.set_viewport_size({"width": 375, "height": 812})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.locator('.action a').click()
                pw.expect(page.locator("#cart")).to_be_visible()
                pw.expect(page.locator("#studio")).to_be_hidden()
                browser.close()
        finally:
            server.shutdown()
            worker.join()


@pytest.mark.parametrize(("tool", "nth", "titles"), [
    ("initialize", 1, ["Basket check incomplete", "Place one order: not run",
                       "Retry the same approval: not run"]),
    ("place_order", 1, ["Basket approved", "Order outcome unknown",
                        "Retry the same approval: not run"]),
    ("place_order", 2, ["Basket approved", "Order recorded", "Retry outcome unknown"]),
    ("list_orders", 1, ["Basket approved", "Order recorded", "Duplicate refused"]),
])
def test_checkout_studio_names_the_step_that_stopped(tool, nth, titles):
    class Sandbox(Handler):
        sandbox = True
        token = ""
        origins = ("*",)

    seen = []

    def respond(route):
        body = route.request.post_data_json or {}
        name = body.get("params", {}).get("name", body.get("method"))
        seen.append(name)
        if name == tool and seen.count(tool) == nth:
            return route.abort()
        route.continue_()

    with ThreadingHTTPServer(("127.0.0.1", 0), Sandbox) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with pw.sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
                page = browser.new_page()
                page.route("**/mcp", respond)
                page.goto(f"http://127.0.0.1:{server.server_port}/#studio")
                page.locator("#runOrder").click()
                pw.expect(page.locator("#stage")).to_have_text("Incomplete")
                pw.expect(page.locator("#steps strong")).to_have_text(titles)
                pw.expect(page.locator("#conclusion")).to_contain_text("Stopped while")
                pw.expect(page.locator("#saveResult")).to_be_hidden()
                assert seen.count(tool) == nth
                browser.close()
        finally:
            server.shutdown()


@pytest.mark.parametrize("sandbox", [True, False])
def test_section_titles_follow_visible_route(sandbox):
    # Render the real landing page, but block all network calls: navigation
    # and history must not depend on any merchant or payment endpoint.
    origin = "http://localhost:8765/"
    with pw.sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
        try:
            page = browser.new_page()
            page.route("**/*", lambda route: route.abort())
            page.route(origin, lambda route: route.fulfill(
                content_type="text/html", body=landing("localhost:8765", sandbox),
            ))
            page.goto(origin)
            store_title = "Sellable · Can AI agents buy from your store?"
            cart_title = "Cart Lab · Sellable"
            fallback_pane, fallback_title = (
                ("check", store_title) if sandbox else ("cart", cart_title)
            )

            def expect_route(pane, title):
                pw.expect(page.locator(f"main > #{pane}")).to_be_visible()
                pw.expect(page).to_have_title(title)

            expect_route(fallback_pane, fallback_title)
            if sandbox:
                for route, title in (
                    ("shop", "Shop · Sellable"),
                    ("studio", "Checkout Studio · Sellable"),
                    ("try", "Inspector · Sellable"),
                    ("proof", "Challenge · Sellable"),
                    ("check", store_title),
                ):
                    page.locator(f'nav a[href="#{route}"]').click()
                    expect_route(route, title)
            page.locator('nav a[href="#cart"]').click()
            expect_route("cart", cart_title)
            page.locator('nav a[href="#batch"]').click()
            expect_route("cart", "Order review · Sellable")
            page.locator('nav a[href="#connect"]').click()
            expect_route("connect", "Integrations · Sellable")
            page.go_back()
            expect_route("cart", "Order review · Sellable")
            page.go_back()
            expect_route("cart", cart_title)

            # Deep links use the containing section, not their raw hash.
            page.goto(origin + "#catalog")
            expect_route("merchant", "Connect a store · Sellable")
            page.goto(origin + "#community")
            expect_route("community", "Community · Sellable")
            page.goto(origin + "#missing-section")
            expect_route(fallback_pane, fallback_title)
            if not sandbox:
                page.goto(origin + "#studio")
                expect_route("cart", cart_title)
        finally:
            browser.close()
