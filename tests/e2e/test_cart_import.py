"""Run with Playwright and Chromium installed, or set PLAYWRIGHT_CHANNEL=chrome."""
import os
from pathlib import Path

import pytest

from mcp_server.http_server import landing

pw = pytest.importorskip("playwright.sync_api")


def test_local_agent_file_requires_explicit_check():
    with pw.sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
        page = browser.new_page()
        page.route("**/*", lambda route: route.abort())
        page.set_content(landing("localhost:8765", True))
        page.locator('nav a[href="#cart"]').click()
        page.locator("#repair").click()
        page.locator("#agentEntry summary").click()
        with page.expect_file_chooser() as chooser:
            page.locator("#openProposal").click()
        chooser.value.set_files(Path(__file__).resolve().parents[2] / "examples/agent-cart.json")
        feedback = page.locator("#proposalFeedback")
        pw.expect(feedback).to_contain_text("File loaded locally")
        pw.expect(page.locator("#gross")).to_contain_text("915")
        page.locator("#applyCart").click()
        pw.expect(page.locator("#state")).to_contain_text("R1_BUDGET")
        page.locator("#repair").click()
        upload = page.locator("#proposalFile")
        file = {"name": "cart.json", "mimeType": "application/json"}
        upload.set_input_files({**file, "buffer": b'[{"sku":"PAD-21","qty":1,"price":0}]'})
        pw.expect(feedback).to_contain_text("File loaded locally")
        page.locator("#applyCart").click()
        pw.expect(feedback).to_contain_text("Cart unchanged")
        upload.set_input_files({**file, "buffer": b"x" * 16001})
        pw.expect(feedback).to_contain_text("16 KB")
        pw.expect(page.locator("#gross")).to_contain_text("915")
        browser.close()


def test_order_review_private_edits_stock_and_exports(tmp_path):
    with pw.sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
        page = browser.new_page()
        page.set_default_timeout(4500)
        requests = []
        page.on("request", lambda req: requests.append(req.url))
        page.route("**/*", lambda route: route.abort())
        page.set_content(landing("localhost:8765", True))
        page.locator('nav a[href="#studio"]').click()
        page.locator(".actions .primary").click()
        page.locator("#demoOrders").click()
        count = page.locator("#batchCount")
        pw.expect(count).to_contain_text("3 blocked")
        page.get_by_role("button", name="Inspect A101").click()
        pw.expect(page.locator("#updateOrder")).to_be_disabled()
        page.locator("#repair").click()
        page.locator("#updateOrder").click()
        pw.expect(count).to_contain_text("2 blocked")
        with page.expect_download() as saved:
            page.locator("#saveDraft").click()
        saved.value.save_as(tmp_path / "orders.csv")
        draft = (tmp_path / "orders.csv").read_text(encoding="utf-8")
        assert "A101,PAD-21,3" in draft and "A104,INK-11,2" in draft
        page.locator("#undoEdit").click()
        pw.expect(count).to_contain_text("3 blocked")
        page.locator("#filter").select_option("blocked")
        pw.expect(page.locator(".orderRow")).to_have_count(3)
        page.locator("#findOrder").fill("A104")
        pw.expect(page.locator(".orderRow")).to_have_count(1)

        def put(selector, body):
            page.locator(selector).set_input_files({
                "name": "orders.csv", "mimeType": "text/csv", "buffer": body.encode()
            })

        put("#file", "sku,name,category,price_inr,stock\nTEA,Assam,drinks,110.50,3")
        pw.expect(page.locator("#batchResults")).to_be_hidden()
        put("#ordersFile", "order_id,sku,qty\nA,TEA,2\nB,TEA,2\nC,TEA,2\nC,TEA,1\nD,X,1")
        pw.expect(count).to_contain_text("2 invalid")
        pw.expect(page.locator("#stockWarning")).to_contain_text("TEA needs 4")
        pw.expect(page.locator("#saveDraft")).to_be_disabled()
        page.locator("#cap").fill("220")
        pw.expect(count).to_contain_text("2 blocked")
        pw.expect(page.locator("#stockWarning")).to_be_hidden()
        put("#ordersFile", "order_id,sku,qty\n=1+1,TEA,2")
        pw.expect(page.locator("#orderError")).to_contain_text("Previous orders retained")
        with page.expect_download() as saved:
            page.locator("#saveReport").click()
        saved.value.save_as(tmp_path / "report.csv")
        report = (tmp_path / "report.csv").read_text(encoding="utf-8")
        assert "A,22100,R1_BUDGET" in report and "D,,INVALID" in report
        assert not [url for url in requests if url.startswith(("http:", "https:"))]
        browser.close()


def test_csv_errors_name_the_row_of_the_file():
    with pw.sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
        page = browser.new_page()
        page.set_default_timeout(4500)
        page.route("**/*", lambda route: route.abort())
        page.set_content(landing("localhost:8765", True))
        page.locator('nav a[href="#studio"]').click()
        page.locator(".actions .primary").click()

        def put(selector, body):
            page.locator(selector).set_input_files({
                "name": "rows.csv", "mimeType": "text/csv", "buffer": body.encode()
            })

        orders = page.locator("#orderError")
        for body, row in [
            ("order_id,sku,qty\nO1,PAD-21,2\n#x,PAD-21,1", 3),
            ("order_id,sku,qty\n\n\nO1,PAD-21,2\n#x,PAD-21,1", 5),
            ("order_id,sku,qty\r\n\r\n\r\nO1,PAD-21,2\r\n#x,PAD-21,1", 5),
            ('order_id,sku,qty\n\nO1,"PAD-21\n",2\n#x,PAD-21,1', 4),
        ]:
            put("#ordersFile", body)
            pw.expect(orders).to_contain_text(f"Use a plain order ID at row {row}.")
        put("#ordersFile", 'order_id,sku,qty\n\nO1,"PAD-21"x,2')
        pw.expect(orders).to_contain_text("quoting and columns at row 3.")

        header = "sku,name,category,price_paise,stock\n"
        put("#file", header + "\n\nTEA,Assam,drinks,11050,3\nTEA,Assam,drinks,11050,3")
        pw.expect(page.locator("body")).to_contain_text("invalid SKU at row 5.")
        browser.close()
