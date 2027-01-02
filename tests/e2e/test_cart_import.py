"""Run with Playwright and Chromium installed, or set PLAYWRIGHT_CHANNEL=chrome."""
import csv
import io
import os
from pathlib import Path

import pytest

from mcp_server.http_server import landing

pw = pytest.importorskip("playwright.sync_api")

def open_store_check(page):
    page.route(
        "http://localhost:8765",
        lambda route: route.fulfill(
            status = 200,
            content_type = "text/html",
            body = landing("localhost:8765" , True),
        ),
    )
    page.goto("http://localhost:8765/")
    page.locator("#checkForm").wait_for(state = "visible")


def test_store_check_shows_connection_error():
    with pw.sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            channel=os.getenv("PLAYWRIGHT_CHANNEL")
        )
        page = browser.new_page()
        page.set_default_timeout(4500)

        try:
            open_store_check(page)

            page.route("**/check", lambda route: route.abort())
            page.locator("#checkStore").fill("www.example.com")
            page.locator("#runCheck").click()

            pw.expect(page.locator("#checkNotice")).to_contain_text(
                "Could not reach SELLABLE"
            )
            pw.expect(page.locator("#runCheck")).to_be_enabled()

        finally:
            browser.close()


def test_store_check_shows_server_errors_for_html_responses():
    with pw.sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            channel = os.getenv("PLAYWRIGHT_CHANNEL")

        )
        page = browser.new_page()
        page.set_default_timeout(4500)

        open_store_check(page)

        page.route("**/check",lambda route: route.fulfill(
                            status = 502,
                            content_type="text/html",
                            body="<html><body>Bad Gateway</body><html>",
        ),
    )
        page.locator("#checkStore").fill("www.example.com")
        page.locator("#runCheck").click()

        pw.expect(page.locator("#checkNotice")).to_contain_text(
            "Something went wrong on SELLABLE's side"

        )
        pw.expect(page.locator("#runCheck")).to_be_enabled()

        browser.close()




@pytest.mark.parametrize(
    ("invalid_encoding", "valid_encoding"),
    [("cp1252", "utf-8"), ("utf-16", "utf-8-sig")],
)
def test_csv_encoding_errors_retain_cart_and_orders(invalid_encoding, valid_encoding):
    with pw.sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
        page = browser.new_page()
        page.route("**/*", lambda route: route.abort())
        page.set_content(landing("localhost:8765", True))
        page.locator('nav a[href="#cart"]').click()

        def upload(selector, csv, encoding):
            page.locator(selector).set_input_files({
                "name": "shop.csv", "mimeType": "text/csv", "buffer": csv.encode(encoding),
            })

        header = "sku,name,category,price_inr,stock\n"
        upload("#file", header + "TEA,Café,drinks,110,3", valid_encoding)
        item = page.locator("#basket .identity")
        pw.expect(item).to_have_count(1)  # the sample cart has two items until the file is loaded
        pw.expect(item).to_contain_text("Café")

        page.locator('nav a[href="#batch"]').click()
        orders_header = "order_id,sku,qty\n"
        upload("#ordersFile", orders_header + "A,TEA,1", valid_encoding)
        order = page.get_by_role("button", name="Inspect A", exact=True)
        pw.expect(order).to_be_visible()

        upload("#ordersFile", orders_header + "B,Thé,2", invalid_encoding)
        orders_error = page.locator("#orderError")
        pw.expect(orders_error).to_contain_text("Previous orders retained")
        pw.expect(order).to_be_visible()
        pw.expect(page.get_by_role("button", name="Inspect B", exact=True)).to_have_count(0)

        page.locator('nav a[href="#cart"]').click()
        upload("#file", header + "TEA,Thé,drinks,110,3", invalid_encoding)
        error = page.locator("#csvError")
        pw.expect(error).to_contain_text("Previous cart retained")
        pw.expect(item).to_contain_text("Café")
        page.locator('nav a[href="#batch"]').click()
        pw.expect(order).to_be_visible()

        for message in (error, orders_error):
            pw.expect(message).to_contain_text("not UTF-8")
            pw.expect(message).to_contain_text('Save it as "CSV UTF-8" in Excel')
        browser.close()


def test_catalog_csv_columns_and_limits():
    with pw.sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
        page = browser.new_page()
        page.route("**/*", lambda route: route.abort())
        page.set_content(landing("localhost:8765", True))
        page.locator('nav a[href="#cart"]').click()

        def upload(body):
            page.locator("#file").set_input_files({
                "name": "shop.csv", "mimeType": "text/csv", "buffer": body.encode()
            })

        extra = "sku,name,category,price_inr,stock,brand\n"
        for body in (
            "name,sku,stock,category,price_inr\nAssam,TEA,3,drinks,110.50",
            extra + 'TEA,Assam,drinks,110.50,3,"Tea, Inc."',
            " Price_Paise ,Stock,,SKU,Name,Category,\n11050,3,,TEA,Assam,drinks,",
        ):
            page.locator("#resetCart").click()
            upload(body)
            pw.expect(page.locator("#source")).to_contain_text("Local CSV")
            pw.expect(page.locator("#basket .identity > *")).to_have_text([
                "Assam", "TEA / drinks", "₹110.5 · 3 in stock"
            ])

        for body, message in (
            ("sku,name,stock,price_inr\nA,Tea,3,10", "missing column: category"),
            ("sku,name,category,stock\nA,Tea,drinks,3", "price_paise (or price_inr)"),
            ("sku,name,category,stock,price_inr,Price_Paise\nA,Tea,drinks,3,10,1000", "both price"),
            ("sku,name,category,stock,price_inr,SKU\nA,Tea,drinks,3,10,B", "duplicate column"),
            (extra + 'A,Tea,drinks,"1,2",3,X', "Invalid INR amount at row 2"),
            (extra + 'A,Tea,drinks,"12,99",3,X', "Invalid INR amount at row 2"),
            (extra + 'A,Tea,drinks,"1,299,00",3,X', "Invalid INR amount at row 2"),
            (extra + "A,Tea,drinks,10.123,3,X", "Invalid INR amount at row 2"),
            (extra + "A,Tea,drinks,10,3", "row 2"),
            (extra + "A,Tea,drinks,10,3,X\nB,Tea,drinks,10,3,X,Y", "row 3"),
            (extra + "A,Tea,drinks,10,3,X\n" * 5001, "5,000 rows"),
            ("x" * 1_000_001, "1 MB"),
        ):
            upload(body)
            pw.expect(page.locator("#csvError")).to_contain_text(message)
            pw.expect(page.locator("#basket")).to_contain_text("TEA / drinks")

        for body, message in (
            ("sku,name,category,price_inr,stock\nT1,Tee,apparel,₹1299,3", "₹1,299"),
            ('sku,name,category,price_inr,stock\nT1,Tee,apparel,"1,299",3', "₹1,299"),
            ('sku,name,category,price_inr,stock\nT1,Tee,apparel,"₹1,29,999.50",3', "₹1,29,999.5"),
        ):
            page.locator("#resetCart").click()
            upload(body)
            pw.expect(page.locator("#source")).to_contain_text("Local CSV")
            pw.expect(page.locator("#basket .identity > *")).to_have_text([
                "Tee", "T1 / apparel", f"{message} · 3 in stock"
            ])
        browser.close()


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

def test_agent_proposal_explains_each_validation_error():
    with pw.sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            channel = os.getenv("PLAYWRIGHT_CHANNEL")
        )
        page = browser.new_page()
        page.route("**/*", lambda route: route.abort())
        page.set_content(landing("localhost:8765", True))

        page.locator('nav a[href="#cart"]').click()
        page.locator("#repair").click()
        page.locator("#agentEntry summary").click()

        proposed = page.locator("#proposed")
        feedback = page.locator("#proposalFeedback")
        gross = page.locator("#gross")

        original_total = gross.inner_text()

        cases = [
            ("not valid json" , "valid JSON"),
            ('{"items":[]}',"list"),
            ('[{"sku":"UNKNOWN-SKU","qty":1}]', "not in the catalog"),
            ('[{"sku":"PAD-21","qty":0}]', "1 to 50"),
            ('[{"sku":"PAD-21","qty":1,"price":10}]', "price"),
            (
                '[{"sku":"PAD-21","qty":1},'
                '{"sku":"pad-21","qty":1}]',
                "duplicate",
          ),
        ]
        for proposal, expected_message in cases:
            proposed.fill(proposal)
            page.locator("#applyCart").click()

            pw.expect(feedback).to_contain_text("Cart unchanged")
            pw.expect(feedback).to_contain_text(expected_message)
            pw.expect(gross).to_have_text(original_total)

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
        put("#ordersFile", "sku,order_id,qty\nTEA,A,1")
        pw.expect(page.locator("#orderError")).to_contain_text("Use order_id,sku,qty")
        put("#ordersFile", "order_id,sku,qty\nA,TEA,1,x,y")
        pw.expect(count).to_contain_text("1 invalid")
        put("#ordersFile", "order_id,sku,qty\nA,TEA,1,x,y,z")
        pw.expect(page.locator("#orderError")).to_contain_text("row 2")
        assert not [url for url in requests if url.startswith(("http:", "https:"))]
        browser.close()


def test_order_review_shows_only_net_changes():
    with pw.sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
        page = browser.new_page()
        page.set_default_timeout(4500)
        page.route("**/*", lambda route: route.abort())
        page.set_content(landing("localhost:8765", True))
        page.locator('nav a[href="#studio"]').click()
        page.locator(".actions .primary").click()
        page.locator("#cap").fill("5000")
        view = page.locator("#changedOrders")

        def load(body):
            page.locator("#ordersFile").set_input_files({
                "name": "orders.csv", "mimeType": "text/csv", "buffer": body.encode()
            })

        def edit(order, *buttons):
            page.get_by_role("button", name=f"Inspect {order}").click()
            for name in buttons:
                page.get_by_role("button", name=name, exact=True).click()
            page.locator("#updateOrder").click()
            pw.expect(page.locator("#batchResults")).to_be_visible()

        def changes():
            pw.expect(view.locator("table")).to_be_visible()
            return [row.split("\t") for row in view.locator("tbody tr").all_inner_texts()]

        load("order_id,sku,qty\nA1,PAD-21,2\nA1,INK-11,1\nA2,PAD-21,1")
        pw.expect(page.locator("#batchCount")).to_contain_text("2 orders")
        pw.expect(view).to_be_hidden()

        # Two edits of one order count once, against the imported file.
        edit("A1", "Increase PAD-21")
        edit("A1", "Increase PAD-21", "Remove INK-11")
        pw.expect(view.locator("summary")).to_have_text("1 order differs from the imported file")
        view.locator("summary").click()
        assert changes() == [["A1", "PAD-21", "2", "4"], ["A1", "INK-11", "1", "Removed"]]

        # A different order gets a product that it did not have. Undo takes only that back.
        page.get_by_role("button", name="Inspect A2").click()
        page.locator("#lookup").fill("INK-11")
        page.locator("#add").click()
        page.locator("#updateOrder").click()
        pw.expect(view.locator("summary")).to_have_text("2 orders differ from the imported file")
        assert changes()[2:] == [["A2", "INK-11", "Not in order", "1"]]
        page.locator("#undoEdit").click()
        pw.expect(view.locator("tbody tr")).to_have_count(2)

        # Editing the order back to what was imported leaves nothing to show.
        page.get_by_role("button", name="Inspect A1").click()
        page.locator("#lookup").fill("INK-11")
        page.locator("#add").click()
        for _ in range(2):
            page.get_by_role("button", name="Decrease PAD-21").click()
        page.locator("#updateOrder").click()
        pw.expect(page.locator("#draftInfo")).to_contain_text("3 edits")
        pw.expect(view).to_be_hidden()

        edit("A2", "Increase PAD-21")
        pw.expect(view).to_be_visible()
        load("order_id,sku,qty\nA2,PAD-21,1")
        pw.expect(page.locator("#batchCount")).to_contain_text("1 orders")
        pw.expect(view).to_be_hidden()
        assert view.locator("tbody tr").count() == 0
        browser.close()


def test_order_review_lists_every_shared_stock_shortage():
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
                "name": "orders.csv", "mimeType": "text/csv", "buffer": body.encode()
            })

        catalog = ["sku,name,category,price_paise,stock"] + [
            "S1,One,office,1000,3",
            "S2,Two,office,1000,3",
            "S3,Three,office,1000,2",
            "S4,Four,office,1000,4",
            "S5,Five,office,1000,5",
            "S6,Six,office,1000,2",
            "BIG,Big,office,500000,10",
        ]
        orders = [
            "order_id,sku,qty",
            "O1,S1,2", "O1,S2,3", "O1,S3,1", "O1,S4,3", "O1,S5,4", "O1,S6,2",
            "O2,S1,2", "O2,S2,2", "O2,S3,2", "O2,S4,3", "O2,S5,2", "O2,S6,1",
            "BLOCK,BIG,2", "BLOCK,S1,2",
        ]
        put("#file", "\n".join(catalog) + "\n")
        pw.expect(page.locator("#source")).to_contain_text("7 SKUs")
        put("#ordersFile", "\n".join(orders) + "\n")

        count = page.locator("#batchCount")
        warning = page.locator("#stockWarning")
        details = page.locator("#stockDetails")
        rows = page.locator("#shortageRows tr")

        pw.expect(count).to_contain_text("1 blocked")
        pw.expect(count).to_contain_text("2 ready for review")
        pw.expect(warning).to_be_visible()
        pw.expect(warning).to_contain_text("S1 needs 4, only 3 available")
        pw.expect(warning).to_contain_text("and 2 more")
        pw.expect(details).to_be_visible()
        pw.expect(details.locator("summary")).to_have_text("Show all 6 shortages")
        pw.expect(rows).to_have_count(6)

        expected = {
            "S1": ["S1", "4", "3", "1"],
            "S2": ["S2", "5", "3", "2"],
            "S3": ["S3", "3", "2", "1"],
            "S4": ["S4", "6", "4", "2"],
            "S5": ["S5", "6", "5", "1"],
            "S6": ["S6", "3", "2", "1"],
        }

        def assert_shortages():
            for sku, cells in expected.items():
                row = page.locator("#shortageRows tr", has=page.locator("td:first-child", has_text=sku))
                pw.expect(row.locator("td")).to_have_text(cells)

        details.locator("summary").click()
        pw.expect(rows).to_have_count(6)
        assert_shortages()

        page.get_by_role("button", name="Inspect O2").click()
        page.get_by_role("button", name="Decrease S1").click()
        page.locator("#updateOrder").click()
        pw.expect(details.locator("summary")).to_have_text("Show all 5 shortages")
        pw.expect(rows).to_have_count(5)
        pw.expect(page.locator("#shortageRows tr", has=page.locator("td:first-child", has_text="S1"))).to_have_count(0)
        pw.expect(details).to_be_visible()

        page.locator("#undoEdit").click()
        pw.expect(details.locator("summary")).to_have_text("Show all 6 shortages")
        pw.expect(rows).to_have_count(6)
        pw.expect(details).to_be_visible()
        assert_shortages()

        put("#ordersFile", "order_id,sku,qty\nFIT,S1,3\n")
        pw.expect(page.locator("#stockWarningBox")).to_be_hidden()
        pw.expect(warning).to_be_hidden()
        pw.expect(details).to_be_hidden()
        pw.expect(rows).to_have_count(0)
        browser.close()
        browser.close()


def test_stock_message_says_unit_only_for_one():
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
                "name": "stock.csv", "mimeType": "text/csv", "buffer": body.encode()
            })

        put("#file", "sku,name,category,price_paise,stock\n"
                     "ZERO,None left,office,1000,0\n"
                     "ONE,One left,office,1000,1\n"
                     "TWO,Two left,office,1000,2\n")
        # The sample store has 3 SKUs too, so check that this file is the one loaded.
        pw.expect(page.locator("#source")).to_contain_text("Local CSV · 3 SKUs")
        put("#ordersFile", "order_id,sku,qty\nA0,ZERO,1\nA1,ONE,2\nA2,TWO,3\n")

        expected = {
            "A0": "Only 0 units available for ZERO.",
            "A1": "Only 1 unit available for ONE.",
            "A2": "Only 2 units available for TWO.",
        }
        pw.expect(page.locator(".orderRow small")).to_have_text(list(expected.values()))
        for order, message in expected.items():
            page.get_by_role("button", name=f"Inspect {order}").click()
            pw.expect(page.locator("#reason")).to_have_text(message)
            page.locator(".backBatch").click()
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
            ("order_id,sku,qty\nO1,PAD-21,2\n=x,PAD-21,1", 3),
            ("order_id,sku,qty\n\n\nO1,PAD-21,2\n=x,PAD-21,1", 5),
            ("order_id,sku,qty\r\n\r\n\r\nO1,PAD-21,2\r\n=x,PAD-21,1", 5),
            ('order_id,sku,qty\n\nO1,"PAD-21\n",2\n=x,PAD-21,1', 4),
        ]:
            put("#ordersFile", body)
            pw.expect(orders).to_contain_text(f"Use a plain order ID at row {row}.")
        put("#ordersFile", 'order_id,sku,qty\n\nO1,"PAD-21"x,2')
        pw.expect(orders).to_contain_text("quoting and columns at row 3.")

        header = "sku,name,category,price_paise,stock\n"
        put("#file", header + "\n\nTEA,Assam,drinks,11050,3\nTEA,Assam,drinks,11050,3")
        pw.expect(page.locator("body")).to_contain_text('Duplicate SKU "TEA" at row 5.')
        browser.close()


def test_order_review_accepts_spreadsheet_csv_variants(tmp_path):
    with pw.sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
        page = browser.new_page()
        page.set_default_timeout(4500)
        page.route("**/*", lambda route: route.abort())
        page.set_content(landing("localhost:8765", True))
        page.locator('nav a[href="#studio"]').click()
        page.locator(".actions .primary").click()

        def put_orders(body):
            page.locator("#ordersFile").set_input_files({
                "name": "orders.csv", "mimeType": "text/csv", "buffer": body.encode()
            })

        def export_draft(name):
            with page.expect_download() as saved:
                page.locator("#saveDraft").click()
            out = tmp_path / name
            saved.value.save_as(out)
            return out.read_text(encoding="utf-8")

        plain = "order_id,sku,qty\nA101,PAD-21,2\nA102,INK-11,1\n"
        put_orders(plain)
        expected_draft = export_draft("plain.csv")

        variants = [
            ("empty_rows.csv", "order_id,sku,qty\nA101,PAD-21,2\nA102,INK-11,1\n,,\n,,\n"),
            ("empty_cols.csv", "order_id,sku,qty,,\nA101,PAD-21,2,,\nA102,INK-11,1,,\n"),
            ("capitals.csv", "Order_ID,SKU,Qty\nA101,PAD-21,2\nA102,INK-11,1\n"),
        ]
        errors = page.locator("#orderError")
        for filename, body in variants:
            put_orders(body)
            pw.expect(errors).to_have_text("")
            assert export_draft(filename) == expected_draft

        put_orders("order_id,sku,qty\n,,\n,PAD-21,2\n")
        pw.expect(errors).to_contain_text("Use a plain order ID at row 3.")

        put_orders("order_id,sku,qty,,\nA101,PAD-21,2,,note\n")
        pw.expect(page.locator("#batchCount")).to_contain_text("1 invalid")

        for bad_header in [
            "order_id,sku\nA101,PAD-21\n",
            "order_id,sku,qty,note\nA101,PAD-21,2,x\n",
        ]:
            put_orders(bad_header)
            pw.expect(errors).to_contain_text("Use order_id,sku,qty and at least one order line.")

        browser.close()


def test_order_review_explains_each_row_mistake():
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

        catalog_lines = ["sku,name,category,price_paise,stock"] + [
            f"SKU-{i:02d},Item {i},office,1000,10" for i in range(1, 22)
        ]
        put("#file", "\n".join(catalog_lines) + "\n")
        pw.expect(page.locator("#source")).to_contain_text("21 SKUs")

        long_html_sku = "<img src=x onerror=alert(1)>" + "X" * 40
        order_lines = [
            "order_id,sku,qty",
            "OK1,SKU-01,2",
            "BAD_UNKNOWN,ZZ-9,1",
            "BAD_REPEAT,SKU-01,1",
            "BAD_REPEAT,SKU-01,2",
            "BAD_NO_QTY,SKU-01,",
            "BAD_QTY,SKU-01,02",
            "BAD_EXTRA,SKU-01,1,bonus",
            f"BAD_HTML,{long_html_sku},1",
        ] + [f"BAD_MANY,SKU-{i:02d},1" for i in range(1, 22)]
        put("#ordersFile", "\n".join(order_lines) + "\n")

        pw.expect(page.locator("#batchCount")).to_contain_text("1 ready for review")
        pw.expect(page.locator("#batchCount")).to_contain_text("7 invalid")

        def row_text(order_id):
            return page.locator(".orderRow", has=page.locator("strong", has_text=order_id))

        pw.expect(row_text("OK1")).to_contain_text("Review")
        pw.expect(row_text("BAD_UNKNOWN")).to_contain_text("Row 3: SKU ZZ-9 is not in the catalog.")
        pw.expect(row_text("BAD_REPEAT")).to_contain_text("Row 5: SKU SKU-01 is repeated in this order.")
        pw.expect(row_text("BAD_NO_QTY")).to_contain_text("Row 6: missing quantity.")
        pw.expect(row_text("BAD_QTY")).to_contain_text("Row 7: quantity 02 must be a whole number from 1 to 50.")
        pw.expect(row_text("BAD_EXTRA")).to_contain_text("Row 8: unexpected extra column.")
        pw.expect(row_text("BAD_MANY")).to_contain_text("Row 30: order exceeds 20 items.")

        html_row = row_text("BAD_HTML")
        pw.expect(html_row).to_contain_text("Row 9: SKU <IMG SRC=X ONERROR=ALERT(1)>XXXXXXXXXXXX… is not in the catalog.")
        pw.expect(page.locator("#reviewRows img")).to_have_count(0)
        browser.close()


def test_catalog_csv_skips_empty_rows():
    with pw.sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
        page = browser.new_page()
        page.set_default_timeout(4500)
        page.route("**/*", lambda route: route.abort())
        page.set_content(landing("localhost:8765", True))
        page.locator('nav a[href="#cart"]').click()

        def upload(body):
            page.locator("#file").set_input_files({
                "name": "shop.csv", "mimeType": "text/csv", "buffer": body.encode()
            })

        header = "sku,name,category,price_inr,stock\n"
        upload(header + ",,,,\nTEA,Assam,drinks,110.50,3\n,,,,\n")
        pw.expect(page.locator("#source")).to_contain_text("Local CSV")
        pw.expect(page.locator("#basket")).to_contain_text("TEA / drinks")

        errors = page.locator("#csvError")
        upload(header + ",,,,\nA,Tea,drinks,,3\n")
        pw.expect(errors).to_contain_text("Invalid INR amount at row 3.")

        upload(header + ",,,,\n,,,,\n")
        pw.expect(errors).to_contain_text("Use at least one product.")
        browser.close()


def test_order_review_accepts_hash_prefixed_ids(tmp_path):
    with pw.sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
        page = browser.new_page()
        page.set_default_timeout(4500)
        page.route("**/*", lambda route: route.abort())
        page.set_content(landing("localhost:8765", True))
        page.locator('nav a[href="#studio"]').click()
        page.locator(".actions .primary").click()

        def put_orders(body):
            page.locator("#ordersFile").set_input_files({
                "name": "orders.csv", "mimeType": "text/csv", "buffer": body.encode("utf-8")
            })

        put_orders("order_id,sku,qty\n#1001,PAD-21,3\n#1001,INK-11,1\nA101,PAD-21,1")
        error = page.locator("#orderError")
        pw.expect(error).to_have_text("")
        pw.expect(page.locator("#batchCount")).to_contain_text("2 ready for review")
        pw.expect(page.locator(".orderRow")).to_have_count(2)
        pw.expect(page.locator(".orderRow strong").first).to_have_text("#1001")
        pw.expect(page.locator("#saveDraft")).to_be_enabled()
        pw.expect(page.locator("#saveReport")).to_be_enabled()

        find = page.locator("#findOrder")
        find.fill("#1001")
        pw.expect(page.locator(".orderRow")).to_have_count(1)
        pw.expect(page.locator(".orderRow strong")).to_have_text("#1001")
        find.fill("100")
        pw.expect(page.locator(".orderRow")).to_have_count(1)
        find.fill("A101")
        pw.expect(page.locator(".orderRow strong")).to_have_text("A101")
        find.fill("")
        pw.expect(page.locator(".orderRow")).to_have_count(2)

        with page.expect_download() as saved:
            page.locator("#saveDraft").click()
        saved.value.save_as(tmp_path / "draft-orders.csv")
        draft = (tmp_path / "draft-orders.csv").read_text(encoding="utf-8").splitlines()
        assert draft == [
            "order_id,sku,qty", "#1001,PAD-21,3", "#1001,INK-11,1", "A101,PAD-21,1"
        ]

        with page.expect_download() as saved:
            page.locator("#saveReport").click()
        saved.value.save_as(tmp_path / "order-review.csv")
        report = (tmp_path / "order-review.csv").read_text(encoding="utf-8").splitlines()
        assert [line.split(",")[:3] for line in report[1:]] == [
            ["#1001", "91500", "PENDING"], ["A101", "27500", "PENDING"]
        ]

        for bad in ("=1001", "+1001", "-1001", "@1001", "##1001", "#", "#-1", "A#1",
                    "#" + "1" * 80, "1" * 81):
            put_orders(f"order_id,sku,qty\n{bad},PAD-21,1")
            pw.expect(error).to_contain_text("Use a plain order ID at row 2. Previous orders retained.")
            pw.expect(page.locator(".orderRow strong").first).to_have_text("#1001")

        longest_hash = "#" + "1" * 79
        longest_plain = "A_1.b-" + "9" * 74
        assert len(longest_hash) == len(longest_plain) == 80
        put_orders(f"order_id,sku,qty\n{longest_hash},PAD-21,1\n{longest_plain},PAD-21,1")
        pw.expect(error).to_have_text("")
        pw.expect(page.locator(".orderRow strong")).to_have_text([longest_hash, longest_plain])


def test_catalog_csv_names_the_wrong_value():
    with pw.sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
        page = browser.new_page()
        page.set_default_timeout(4500)
        page.route("**/*", lambda route: route.abort())
        page.set_content(landing("localhost:8765", True))
        page.locator('nav a[href="#cart"]').click()
        errors = page.locator("#csvError")

        for rows, message in (
            ("A,,drinks,10,3", "Missing name at row 2."),
            ("A,Tea,,10,3", "Missing category at row 2."),
            ("A,Tea,drinks,0,3", 'Invalid price "0" at row 2.'),
            ("A,Tea,drinks,10,-1", 'Invalid stock "-1" at row 2.'),
            ("A,Tea,drinks,10,ten", 'Invalid stock "ten" at row 2.'),
            ("A,Tea,drinks,10,", 'Invalid stock "" at row 2.'),
            (",Tea,drinks,10,3", "Missing SKU at row 2."),
            ("A B,Tea,drinks,10,3", 'Invalid SKU "A B" at row 2.'),
            ("A,Tea,drinks,10,3\nA,Tea,drinks,10,3", 'Duplicate SKU "A" at row 3.'),
            ("A,Tea,drinks,10," + "x" * 50, 'Invalid stock "' + "x" * 40 + '…" at row 2.'),
            ("A,Tea,drinks,10,<b>x</b>", 'Invalid stock "<b>x</b>" at row 2.'),
        ):
            page.locator("#file").set_input_files({
                "name": "shop.csv", "mimeType": "text/csv",
                "buffer": ("sku,name,category,price_inr,stock\n" + rows + "\n").encode()
            })
            pw.expect(errors).to_contain_text(message)

        pw.expect(errors.locator("b")).to_have_count(0)
        browser.close()


def test_product_picker_shows_stock_and_in_stock_only_filter():
    with pw.sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
        page = browser.new_page()
        page.route("**/*", lambda route: route.abort())
        page.set_content(landing("localhost:8765", True))
        page.locator('nav a[href="#cart"]').click()
        page.locator("#file").set_input_files({
            "name": "shop.csv", "mimeType": "text/csv",
            "buffer": (
                b"sku,name,category,price_inr,stock\n"
                b"BASE,Base item,office,100,0\n"
                b"ZERO,Zero item,office,100,0\n"
                b"ONE,One item,office,100,1\n"
                b"MANY,Many item,office,100,7\n"
            ),
        })

        options = page.locator("#pick option")
        basket = page.locator("#basket")
        state = page.locator("#state")
        # Zero-stock products stay selectable by default, with units shown.
        pw.expect(page.locator("#inStockOnly")).not_to_be_checked()
        pw.expect(options).to_have_text([
            "ZERO · Zero item · 0 in stock",
            "ONE · One item · 1 in stock",
            "MANY · Many item · 7 in stock",
        ])
        pw.expect(basket).to_contain_text("BASE / office")
        pw.expect(state).to_have_text("Blocked / STOCK")
        saved_basket = basket.text_content()
        saved_total = page.locator("#gross").inner_text()

        # Toggling during a search only filters the picker.
        page.locator("#lookup").fill("item")
        page.locator("#inStockOnly").check()
        pw.expect(options).to_have_text([
            "ONE · One item · 1 in stock",
            "MANY · Many item · 7 in stock",
        ])
        pw.expect(basket).to_have_text(saved_basket)
        pw.expect(state).to_have_text("Blocked / STOCK")
        pw.expect(page.locator("#gross")).to_have_text(saved_total)

        # A search with only zero-stock matches has nothing to add while filtered.
        page.locator("#lookup").fill("zero")
        pw.expect(options).to_have_text(["No more matches"])
        pw.expect(page.locator("#add")).to_be_disabled()
        pw.expect(basket).to_have_text(saved_basket)
        pw.expect(state).to_have_text("Blocked / STOCK")

        # Unchecking brings the zero-stock product back for refusal fixtures.
        page.locator("#inStockOnly").uncheck()
        pw.expect(options).to_have_text(["ZERO · Zero item · 0 in stock"])
        page.locator("#add").click()
        pw.expect(basket).to_contain_text("ZERO / office")
        pw.expect(state).to_have_text("Blocked / STOCK")
        browser.close()


def test_fixture_round_trip_mismatch_and_refusal(tmp_path):
    import json

    with pw.sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
        requests = []

        # 1. Export a customized fixture from the first tab.
        page = browser.new_page()
        page.set_default_timeout(4500)
        page.on("request", lambda req: requests.append(req.url))
        page.route("**/*", lambda route: route.abort())
        page.set_content(landing("localhost:8765", True))
        page.locator('nav a[href="#cart"]').click()
        page.locator("#cap").fill("1500")
        page.locator("#repair").wait_for(state="hidden")
        page.get_by_role("button", name="Increase INK-11").click()
        with page.expect_download() as saved:
            page.locator("#exportCase").click()
        fixture_path = tmp_path / "cart.json"
        saved.value.save_as(fixture_path)
        exported = json.loads(fixture_path.read_text(encoding="utf-8"))
        expected_total = page.locator("#gross").inner_text()
        expected_state = page.locator("#state").inner_text()
        page.close()

        # 2. Round-trip the exported fixture into a fresh tab.
        fresh = browser.new_page()
        fresh.set_default_timeout(4500)
        fresh.on("request", lambda req: requests.append(req.url))
        fresh.route("**/*", lambda route: route.abort())
        fresh.set_content(landing("localhost:8765", True))
        fresh.locator('nav a[href="#cart"]').click()
        fresh.locator("#fixtureFile").set_input_files(fixture_path)

        pw.expect(fresh.locator("#source")).to_have_text("Local fixture · 2 SKUs")
        pw.expect(fresh.locator("#cap")).to_have_value("1500")
        pw.expect(fresh.locator("#scope")).to_have_value("office")
        pw.expect(fresh.locator("#basket .identity")).to_have_count(2)
        pw.expect(fresh.locator("#gross")).to_have_text(expected_total)
        pw.expect(fresh.locator("#state")).to_have_text(expected_state)
        pw.expect(fresh.locator("#fixtureNotice")).to_be_hidden()
        pw.expect(fresh.locator("#csvError")).to_have_text("")

        # 3. Expectation mismatches are flagged while showing the recomputed verdict.
        edited_total = {**exported, "total_paise": exported["total_paise"] + 5000}
        fresh.locator("#fixtureFile").set_input_files({
            "name": "edited-total.json", "mimeType": "application/json",
            "buffer": json.dumps(edited_total).encode("utf-8"),
        })
        notice = fresh.locator("#fixtureNotice")
        pw.expect(notice).to_be_visible()
        pw.expect(notice).to_contain_text("expected total")
        pw.expect(notice).to_contain_text("Showing recomputed result.")
        pw.expect(fresh.locator("#gross")).to_have_text(expected_total)

        edited_verdict = {**exported, "expected": "PENDING"}
        fresh.locator("#fixtureFile").set_input_files({
            "name": "edited-verdict.json", "mimeType": "application/json",
            "buffer": json.dumps(edited_verdict).encode("utf-8"),
        })
        pw.expect(notice).to_be_visible()
        pw.expect(notice).to_contain_text("expected verdict PENDING")
        pw.expect(notice).to_contain_text("recomputed STOCK")
        pw.expect(fresh.locator("#state")).to_have_text(expected_state)

        # Editing the cart clears the mismatch notice.
        fresh.get_by_role("button", name="Increase PAD-21").click()
        pw.expect(notice).to_be_hidden()

        # 4. Refused files leave the current custom catalog and basket untouched.
        fresh.locator("#file").set_input_files({
            "name": "shop.csv", "mimeType": "text/csv",
            "buffer": "sku,name,category,price_inr,stock\nTEA,Café,drinks,110,3\nMUG,Mug,drinks,250,5\n".encode(),
        })
        pw.expect(fresh.locator("#source")).to_have_text("Local CSV · 2 SKUs")
        pw.expect(fresh.locator("#basket .identity")).to_contain_text(["Café"])
        saved_source = fresh.locator("#source").inner_text()
        saved_pick = fresh.locator("#pick option").all_text_contents()
        saved_basket = fresh.locator("#basket").text_content()
        saved_total = fresh.locator("#gross").inner_text()

        error = fresh.locator("#csvError")
        bad_cases = [
            ({**exported, "schema": "sellable/cart-v2"}, "Unsupported schema"),
            (
                {**exported, "items": [{"sku": "MISSING-9", "qty": 1}]},
                'Unknown SKU "MISSING-9" in items.',
            ),
            (
                {**exported, "items": [{"sku": "<b>x</b>", "qty": 1}]},
                'Unknown SKU "<b>x</b>" in items.',
            ),
        ]
        for payload, message in bad_cases:
            fresh.locator("#fixtureFile").set_input_files({
                "name": "bad.json", "mimeType": "application/json",
                "buffer": json.dumps(payload).encode("utf-8"),
            })
            pw.expect(error).to_contain_text(message)
            pw.expect(error).to_contain_text("Previous workspace retained.")
            pw.expect(fresh.locator("#source")).to_have_text(saved_source)
            assert fresh.locator("#pick option").all_text_contents() == saved_pick
            pw.expect(fresh.locator("#basket")).to_have_text(saved_basket)
            pw.expect(fresh.locator("#gross")).to_have_text(saved_total)

        for raw, message in [
            (b"{not-json", "Fixture is not valid JSON."),
            (b"\xff\xfe", "This fixture is not valid UTF-8."),
        ]:
            fresh.locator("#fixtureFile").set_input_files({
                "name": "bad.json", "mimeType": "application/json", "buffer": raw,
            })
            pw.expect(error).to_contain_text(message)
            pw.expect(error).to_contain_text("Previous workspace retained.")
            pw.expect(fresh.locator("#source")).to_have_text(saved_source)
            assert fresh.locator("#pick option").all_text_contents() == saved_pick
            pw.expect(fresh.locator("#basket")).to_have_text(saved_basket)
            pw.expect(fresh.locator("#gross")).to_have_text(saved_total)

        pw.expect(error.locator("b")).to_have_count(0)
        assert not [url for url in requests if url.startswith(("http:", "https:"))]
        browser.close()


def test_filtered_order_review_export(tmp_path):
    with pw.sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
        page = browser.new_page()
        page.set_default_timeout(4500)
        page.route("**/*", lambda route: route.abort())
        page.set_content(landing("localhost:8765", True))
        page.locator('nav a[href="#studio"]').click()
        page.locator(".actions .primary").click()

        rows = ["order_id,sku,qty"]
        expected_matches = [f"MATCH-{i:02d}" for i in range(1, 46)]
        rows.extend(f"{oid},PAD-21,4" for oid in expected_matches)
        rows.extend(f"OTHER-{i:02d},PAD-21,4" for i in range(1, 4))
        rows.extend(["MATCH-46,INK-11,1", "MATCH-47,INK-11,1", 'BAD-1,"BAD""SKU",1'])
        page.locator("#ordersFile").set_input_files({
            "name": "orders.csv",
            "mimeType": "text/csv",
            "buffer": "\n".join(rows).encode("utf-8"),
        })

        def read_export(button_id, filename):
            with page.expect_download() as saved:
                page.locator(button_id).click()
            target = tmp_path / filename
            saved.value.save_as(target)
            assert target.read_bytes().startswith(b"\xef\xbb\xbf")
            return list(csv.DictReader(io.StringIO(target.read_text(encoding="utf-8-sig"))))

        page.locator("#filter").select_option("R1_BUDGET")
        page.locator("#findOrder").fill("MATCH-")
        pw.expect(page.locator(".orderRow")).to_have_count(40)
        pw.expect(page.locator("#showMore")).to_be_visible()

        filtered = read_export("#saveFilteredReport", "filtered.csv")
        assert [row["order_id"] for row in filtered] == expected_matches

        full = read_export("#saveReport", "full.csv")
        assert len(full) == 51

        page.locator("#filter").select_option("INVALID")
        page.locator("#findOrder").fill("BAD")
        quoted = read_export("#saveFilteredReport", "quoted.csv")
        assert [row["order_id"] for row in quoted] == ["BAD-1"]
        assert 'BAD"SKU' in quoted[0]["reason"]

        page.locator("#findOrder").fill("NO-SUCH-ORDER")
        pw.expect(page.locator("#reviewRows")).to_contain_text("No matching orders.")
        empty = read_export("#saveFilteredReport", "empty.csv")
        assert empty == []
        browser.close()


def test_order_review_lists_every_invalid_line():
    with pw.sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
        page = browser.new_page()
        page.set_default_timeout(4500)
        page.route("**/*", lambda route: route.abort())
        page.set_content(landing("localhost:8765", True))
        page.locator('nav a[href="#studio"]').click()
        page.locator(".actions .primary").click()

        def put(body):
            page.locator("#ordersFile").set_input_files({
                "name": "orders.csv", "mimeType": "text/csv", "buffer": body.encode()
            })

        rows = page.locator(".orderRow")
        put("order_id,sku,qty\nA,NOPE,1\n\nA,PAD-21,0\nB,PAD-21,1")
        pw.expect(rows.nth(0)).to_contain_text("Row 2: SKU NOPE is not in the catalog.")
        pw.expect(rows.nth(0)).to_contain_text("Row 4: quantity 0")
        pw.expect(page.get_by_role("button", name="Inspect B")).to_be_enabled()
        pw.expect(page.locator("#saveDraft")).to_be_disabled()

        put("order_id,sku,qty\n" + "A,NOPE,1\n" * 5)
        pw.expect(rows.locator("small")).to_contain_text("And 2 more.")
        pw.expect(rows.locator("li").last).to_be_hidden()
        rows.get_by_text("Show all 5 errors").click()
        pw.expect(rows.locator("li")).to_have_count(5)
        pw.expect(rows.locator("li").last).to_contain_text("Row 6")
        browser.close()


def test_cart_picker_show_more_reaches_every_match():
    with pw.sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
        page = browser.new_page()
        page.set_default_timeout(4500)
        page.route("**/*", lambda route: route.abort())
        page.set_content(landing("localhost:8765", True))
        page.locator('nav a[href="#cart"]').click()

        rows = ["sku,name,category,price_paise,stock"] + [
            f"ITEM-{i:03d},Test item {i:03d},office,1000,5" for i in range(1, 127)
        ]

        def upload():
            page.locator("#file").set_input_files({
                "name": "shop.csv", "mimeType": "text/csv",
                "buffer": "\n".join(rows).encode(),
            })

        pick = page.locator("#pick")
        options = page.locator("#pick option")
        more = page.get_by_role("button", name="Show more")

        def show_more():
            more.focus()
            more.press("Enter")

        def showing(shown, total):
            pw.expect(page.get_by_text(f"Showing {shown} of {total} matches")).to_be_visible()
            pw.expect(options).to_have_count(shown)

        upload()
        showing(100, 125)
        show_more()
        showing(125, 125)
        pw.expect(more).to_be_hidden()
        pw.expect(pick).to_be_focused()
        pw.expect(pick).to_have_value("ITEM-102")

        pick.select_option("ITEM-126")
        page.locator("#add").click()
        pw.expect(page.locator("#basket .identity")).to_have_count(2)
        showing(100, 124)

        page.locator("#lookup").fill("ITEM-12")
        showing(6, 6)
        page.locator("#lookup").fill("")
        showing(100, 124)
        pw.expect(page.locator("#basket .identity")).to_have_count(2)

        show_more()
        showing(124, 124)
        page.locator("#inStockOnly").check()
        showing(100, 124)

        show_more()
        upload()
        showing(100, 125)
        browser.close()


def test_cart_and_order_review_name_all_blocked_items():
    catalog_rows = ["sku,name,category,price_paise,stock"]
    for i in range(1, 8):
        catalog_rows.append(f"BAD-{i},Blocked {i},electronics,100,10")
    for i in range(1, 8):
        catalog_rows.append(f"LOW-{i},Short {i},office,100,1")
    catalog_bytes = "\n".join(catalog_rows).encode()

    orders_rows = [
        "order_id,sku,qty",
        "CAT1,BAD-1,1",
        "CAT2,BAD-1,1",
        "CAT2,BAD-2,1",
        "CAT7,BAD-1,1",
        "CAT7,BAD-2,1",
        "CAT7,BAD-3,1",
        "CAT7,BAD-4,1",
        "CAT7,BAD-5,1",
        "CAT7,BAD-6,1",
        "CAT7,BAD-7,1",
        "STK1,LOW-1,2",
        "STK2,LOW-1,2",
        "STK2,LOW-2,2",
        "STK7,LOW-1,2",
        "STK7,LOW-2,2",
        "STK7,LOW-3,2",
        "STK7,LOW-4,2",
        "STK7,LOW-5,2",
        "STK7,LOW-6,2",
        "STK7,LOW-7,2",
    ]
    orders_bytes = "\n".join(orders_rows).encode()

    with pw.sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
        page = browser.new_page()
        page.set_default_timeout(4500)
        page.route("**/*", lambda route: route.abort())
        page.set_content(landing("localhost:8765", True))
        page.locator('nav a[href="#cart"]').click()

        page.locator("#file").set_input_files({
            "name": "blocked.csv",
            "mimeType": "text/csv",
            "buffer": catalog_bytes,
        })
        pw.expect(page.locator("#source")).to_contain_text("14 SKUs")
        page.locator("#scope").select_option("office")
        page.locator("#cap").fill("10000")

        # 1 blocked category item in Cart Lab
        pw.expect(page.locator("#reason")).to_contain_text(
            "BAD-1 is outside the allowed category."
        )

        # 2 blocked category items in Cart Lab
        page.locator("#pick").select_option("BAD-2")
        page.locator("#add").click()
        pw.expect(page.locator("#reason")).to_contain_text(
            "Outside the allowed category: BAD-1, BAD-2."
        )

        # 7 blocked category items in Cart Lab
        for i in range(3, 8):
            page.locator("#pick").select_option(f"BAD-{i}")
            page.locator("#add").click()
        pw.expect(page.locator("#reason")).to_contain_text(
            "Outside the allowed category: BAD-1, BAD-2, BAD-3, BAD-4, BAD-5 and 2 more."
        )

        # Order review report checks (1, 2, 7 for both category and stock)
        page.locator("#ordersFile").set_input_files({
            "name": "orders.csv",
            "mimeType": "text/csv",
            "buffer": orders_bytes,
        })
        rows = page.locator("#reviewRows .orderRow")
        pw.expect(rows.filter(has_text="CAT1")).to_contain_text(
            "BAD-1 is outside the allowed category."
        )
        pw.expect(rows.filter(has_text="CAT2")).to_contain_text(
            "Outside the allowed category: BAD-1, BAD-2."
        )
        pw.expect(rows.filter(has_text="CAT7")).to_contain_text(
            "Outside the allowed category: BAD-1, BAD-2, BAD-3, BAD-4, BAD-5 and 2 more."
        )
        pw.expect(rows.filter(has_text="STK1")).to_contain_text(
            "Only 1 unit available for LOW-1."
        )
        pw.expect(rows.filter(has_text="STK2")).to_contain_text(
            "Not enough stock: LOW-1 (1 left), LOW-2 (1 left)."
        )
        pw.expect(rows.filter(has_text="STK7")).to_contain_text(
            "Not enough stock: LOW-1 (1 left), LOW-2 (1 left), LOW-3 (1 left), LOW-4 (1 left), LOW-5 (1 left) and 2 more."
        )

        browser.close()
