"""Exercise the shopping UI without sending traffic to a real shop."""
import os

import pytest

from deploy.vercel.collection import embed
from mcp_server.http_server import landing

pw = pytest.importorskip("playwright.sync_api")


def test_storefront_recheck_changes_and_budget():
    item = dict(name="Watch", sku="123", option="Black", paise=50000, image="", handle="watch")

    second = dict(item, sku="456", name="Buds | </script>", handle="buds", paise=70000)
    collection = {
        "date": "2026-12-19",
        "slides": ["123", "456"],
        "items": [dict(item, category="Watches", preview="data:,"),
                  dict(second, category="Earbuds", preview="data:,")],
    }
    html = embed(landing("localhost", True), collection)
    assert "Buds | </script>" not in html
    returned = [item]

    def respond(route):
        request = route.request
        if request.url == "http://localhost/":
            return route.fulfill(content_type="text/html", body=html)
        assert request.url == "http://localhost/storefront"
        if "term" in request.post_data_json:
            return route.fulfill(json={"products": [[item]]})
        assert request.post_data_json == {"store": "boat", "items": [{"sku": "123", "qty": 1}]}
        route.fulfill(json={"variants": returned, "subtotal": item["paise"]})

    with pw.sync_playwright() as p:
        browser = p.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
        page = browser.new_page(viewport={"width": 375, "height": 812})
        page.set_default_timeout(5000)
        page.route("**/*", respond)
        page.goto("http://localhost/")
        page.click("#nextFeature")
        pw.expect(page.locator("#featureName")).to_have_text("Buds")
        page.locator(".heart").first.click()
        page.reload()
        page.click("#showSaved")
        pw.expect(page.locator("#shelf article")).to_have_count(1)
        page.click("#collectionBtn")
        page.select_option("#sortProducts", "desc")
        pw.expect(page.locator("#shelf a").first).to_contain_text("Buds")
        page.locator(".compare").first.click()
        page.locator(".compare").last.click()
        page.click("#openCompare")
        pw.expect(page.locator("#compareRows article")).to_have_count(2)
        page.click("#resetCompare")
        page.fill("#ceiling", "1199")
        page.click("#pairBtn")
        pw.expect(page.locator("#pairList button")).to_have_count(0)
        page.keyboard.press("Escape")
        page.fill("#ceiling", "1200")
        page.click("#pairBtn")
        page.click("#pairList button")
        pw.expect(page.locator("#bagCount")).to_have_text("2")
        pw.expect(page.locator("#retailer")).to_be_disabled()
        pw.expect(page.locator("#handoff")).to_be_hidden()
        page.check("#afford")
        pw.expect(page.locator("#shelf article")).to_have_count(0)
        page.uncheck("#afford")
        page.click("#emptyBag")
        page.click("#findProducts")
        page.click(".itemPrice button")
        page.fill("#ceiling", "499")
        pw.expect(page.locator("#reprice")).to_be_disabled()
        page.fill("#ceiling", "600")
        item["paise"] = 55000
        page.click("#reprice")
        pw.expect(page.locator("#quoteNote")).to_contain_text("Prices changed")
        pw.expect(page.locator("#handoff")).to_be_hidden()
        page.click("#reprice")
        pw.expect(page.locator("#handoff")).to_have_attribute(
            "href", "https://www.boat-lifestyle.com/cart/123:1?storefront=true"
        )
        returned[0] = {**item, "sku": "124"}
        page.click("#reprice")
        pw.expect(page.locator("#quoteNote")).to_contain_text("Could not verify these cart items")
        pw.expect(page.locator("#handoff")).to_be_hidden()
        assert page.locator("#handoff").get_attribute("href") is None
        returned[0] = item
        page.click("#reprice")
        pw.expect(page.locator("#handoff")).to_be_visible()
        page.click(".qtyLine button:last-of-type")
        assert page.locator("#handoff").get_attribute("href") is None
        pw.expect(page.locator("#reprice")).to_be_disabled()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        browser.close()
