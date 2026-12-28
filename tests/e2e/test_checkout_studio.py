"""Browser checks against the real sandbox transport with no payment credentials."""
import json
import os
import threading
from http.server import ThreadingHTTPServer

import pytest

from mcp_server.http_server import Handler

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
