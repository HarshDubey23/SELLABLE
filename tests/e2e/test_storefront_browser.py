"""Exercise the shopping UI without sending traffic to a real shop."""
import json
import os
import re
from pathlib import Path

import pytest

from mcp_server.http_server import landing

pw = pytest.importorskip("playwright.sync_api")


def test_storefront_recheck_changes_and_budget():
    item = dict(name="Watch", sku="123", option="Black", paise=50000, image="", handle="watch")

    returned = [item]

    def respond(route):
        request = route.request
        if request.url == "http://localhost/":
            return route.fulfill(content_type="text/html", body=landing("localhost", True))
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
        page.goto("http://localhost/#shop")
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


@pytest.mark.parametrize(("failure", "message"), [
    ("timeout", "The store took too long to answer. Try again."),
    ("offline", "You appear to be offline. Reconnect, then try again."),
    ("network", "Could not reach the store. Check your connection and try again."),
    ("not-json", "The store sent a reply we could not read. Try again shortly."),
    ("wrong-shape", "The store sent a reply we could not read. Try again shortly."),
    ("store-error", "<b>Wait a minute before trying again.</b>"),
    ("no-error-text", "Store unavailable. Try again shortly."),
])
@pytest.mark.parametrize("action", ["search", "reprice"])
def test_storefront_failure_keeps_basket_and_allows_retry(action, failure, message):
    item = dict(name="Watch", sku="123", option="Black", paise=50000, image="", handle="watch")
    failing = [False]
    posts = []

    def respond(route):
        if route.request.method == "GET":
            return route.fulfill(content_type="text/html", body=landing("localhost", True))
        posts.append(route.request.post_data_json)
        if failing[0]:
            if failure == "timeout":
                return None  # Never answer: the page has to abort it.
            if failure in ("offline", "network"):
                return route.abort()
            if failure == "not-json":
                return route.fulfill(status=502, content_type="text/html", body="<h1>Bad gateway</h1>")
            if failure == "wrong-shape":
                return route.fulfill(json={})
            return route.fulfill(status=429, json={"error": message} if failure == "store-error" else {})
        if "term" in posts[-1]:
            return route.fulfill(json={"products": [[item]]})
        route.fulfill(json={"variants": [item], "subtotal": item["paise"]})

    with pw.sync_playwright() as p:
        browser = p.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
        page = browser.new_page(viewport={"width": 375, "height": 812})
        page.set_default_timeout(5000)
        page.clock.install()
        page.route("**/*", respond)
        page.goto("http://localhost/#shop")
        page.click("#findProducts")
        page.click(".itemPrice button")
        page.click("#reprice")
        pw.expect(page.locator("#handoff")).to_be_visible()
        basket = page.locator("#picks").inner_text()

        button = "#findProducts" if action == "search" else "#reprice"
        status = "#shopNotice" if action == "search" else "#quoteNote"
        failing[0] = True
        if failure == "offline":
            page.context.set_offline(True)
        before = len(posts)
        page.click(button)
        if failure == "timeout":
            pw.expect(page.locator("#shop")).to_have_attribute("aria-busy", "true")
            page.evaluate("document.getElementById('reprice').click()")
            page.clock.fast_forward(15_000)

        pw.expect(page.locator(status)).to_have_text(message)
        assert page.locator(f"{status} *").count() == 0
        assert page.locator("#shop").get_attribute("aria-busy") is None
        for area in ("shopping", "finder", "suggestions"):
            assert not page.evaluate("id => document.getElementById(id).inert", area)
        assert page.locator("#picks").inner_text() == basket
        assert page.locator("#handoff").get_attribute("href") is None
        pw.expect(page.locator("#handoff")).to_be_hidden()
        assert len(posts) == before + 1

        failing[0] = False
        page.context.set_offline(False)
        page.click(button)
        if action == "search":
            pw.expect(page.locator(status)).to_contain_text("Available matches")
        else:
            pw.expect(page.locator("#handoff")).to_be_visible()
        assert page.locator("#picks").inner_text() == basket
        assert len(posts) == before + 2
        browser.close()


def test_store_check_shows_every_result_and_explains_a_refusal():
    result = {"store": "shop.example", "country": "GB", "ok": False, "checks": [
        {"name": "profile", "status": "ok", "detail": "agents can connect"},
        {"name": "cart", "status": "fail", "detail": "<img src=x onerror=alert(1)> the cart refused it"},
        {"name": "sold-out", "status": "skip", "detail": "Search listed nothing sold out"}]}
    replies = [(200, result), (422, {"error": "shop.example answered HTTP 429."})]

    def respond(route):
        request = route.request
        if request.method == "GET":
            return route.fulfill(content_type="text/html", body=landing("localhost", True))
        assert request.url == "http://localhost/check"
        assert request.post_data_json == {"store": "shop.example", "country": "GB"}
        status, body = replies.pop(0)
        route.fulfill(status=status, json=body)

    with pw.sync_playwright() as p:
        browser = p.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
        page = browser.new_page(viewport={"width": 375, "height": 812})
        page.set_default_timeout(5000)
        page.route("**/*", respond)
        page.goto("http://localhost/?store=shop.example&country=GB")
        page.click("#runCheck")
        pw.expect(page.locator("#checkVerdict")).to_have_text("shop.example: 1 problem an agent would hit before checkout (2 completed, 1 skipped)")
        pw.expect(page.locator("#checkVerdict")).to_be_focused()
        rows = page.locator("#checkList li")
        pw.expect(rows).to_have_count(3)
        for i, word in enumerate(["Works", "Problem", "Not tested"]):
            pw.expect(rows.nth(i)).to_contain_text(word)
            assert rows.nth(i).evaluate("e => getComputedStyle(e).position") == "static"
        assert page.locator("#checkList img").count() == 0
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.click("#runCheck")
        pw.expect(page.locator("#checkNotice")).to_have_text(
            "Could not check this store: shop.example answered HTTP 429.")
        pw.expect(page.locator("#checkReport")).to_be_hidden()
        browser.close()


def test_store_check_cancel_ignores_late_response():
    def respond(route):
        route.fulfill(content_type="text/html", body=landing("localhost", True))

    with pw.sync_playwright() as p:
        browser = p.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
        page = browser.new_page(viewport={"width": 375, "height": 812})
        page.set_default_timeout(5000)
        page.add_init_script("""
            window.__checkRequests = [];
            window.fetch = (url, options) => {
                if (url !== '/check') return Promise.reject(new Error('unexpected fetch: ' + url));
                return new Promise((resolve, reject) => {
                    window.__checkRequests.push({resolve, reject, options});
                });
            };
        """)
        page.route("**/*", respond)
        page.goto("http://localhost/?store=first.example&country=GB")
        store = page.locator("#checkStore")
        run = page.locator("#runCheck")
        cancel = page.locator("#cancelCheck")
        notice = page.locator("#checkNotice")

        run.click()
        pw.expect(run).to_be_disabled()
        pw.expect(cancel).to_be_visible()
        pw.expect(cancel).to_be_focused()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.keyboard.press("Enter")
        pw.expect(notice).to_have_text("Check cancelled. You can try again now.")
        pw.expect(run).to_be_enabled()
        pw.expect(cancel).to_be_hidden()
        pw.expect(store).to_be_focused()
        assert page.evaluate("window.__checkRequests[0].options.signal.aborted")

        store.fill("second.example")
        run.click()
        pw.expect(cancel).to_be_visible()
        assert page.evaluate("window.__checkRequests.length") == 2

        def finish(index, name):
            page.evaluate("""([index, name]) => {
                window.__checkRequests[index].resolve(new Response(JSON.stringify({
                    store: name, country: 'GB',
                    checks: [{name: 'profile', status: 'ok', detail: name}],
                }), {status: 200, headers: {'Content-Type': 'application/json'}}));
            }""", [index, name])

        finish(1, "second.example")
        expected = "second.example: no problems found up to the cart (1 completed, 0 skipped)"
        pw.expect(page.locator("#checkVerdict")).to_have_text(expected)
        pw.expect(run).to_be_enabled()
        pw.expect(cancel).to_be_hidden()
        finish(0, "first.example")
        page.evaluate("() => new Promise(resolve => setTimeout(resolve, 0))")
        pw.expect(page.locator("#checkVerdict")).to_have_text(expected)
        pw.expect(page.locator("#checkList")).to_contain_text("second.example")
        pw.expect(page.locator("#checkList")).not_to_contain_text("first.example")
        pw.expect(notice).to_have_text("")
        browser.close()


def test_store_check_timeout_message():
    def respond(route):
        route.fulfill(content_type="text/html", body=landing("localhost", True))

    with pw.sync_playwright() as p:
        browser = p.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
        page = browser.new_page(viewport={"width": 375, "height": 812})
        page.set_default_timeout(5000)
        page.clock.install()
        page.add_init_script("""
            window.fetch = (url, options) => new Promise((resolve, reject) => {
                options.signal.addEventListener('abort', () => {
                    reject(new DOMException('Aborted', 'AbortError'));
                });
            });
        """)
        page.route("**/*", respond)
        page.goto("http://localhost/?store=shop.example&country=GB")
        page.locator("#runCheck").click()
        pw.expect(page.locator("#cancelCheck")).to_be_visible()
        page.clock.fast_forward(70_000)
        pw.expect(page.locator("#checkNotice")).to_have_text(
            "No answer in time. The store may be slow or blocking us. Try again in a few minutes."
        )
        pw.expect(page.locator("#runCheck")).to_be_enabled()
        pw.expect(page.locator("#cancelCheck")).to_be_hidden()
        browser.close()


@pytest.mark.parametrize(("statuses", "verdict"), [
    (["skip", "skip"], "no checks were run (0 completed, 2 skipped)"),
    (["ok", "skip"], "no problems found up to the cart (1 completed, 1 skipped)"),
    (["fail"], "1 problem an agent would hit before checkout (1 completed, 0 skipped)"),
    ([], "no checks were run (0 completed, 0 skipped)"),
])
def test_store_check_names_rows_and_counts_skips(statuses, verdict):
    checks = [{"name": f"step{i}", "status": s, "detail": "info"} for i, s in enumerate(statuses)]
    result = {"store": "shop.example", "country": "GB", "checks": checks}

    def respond(route):
        if route.request.method == "GET":
            return route.fulfill(content_type="text/html", body=landing("localhost", True))
        route.fulfill(json=result)

    with pw.sync_playwright() as p:
        browser = p.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
        page = browser.new_page(viewport={"width": 375, "height": 812})
        page.set_default_timeout(5000)
        page.route("**/*", respond)
        page.goto("http://localhost/?store=shop.example&country=GB")
        page.click("#runCheck")
        pw.expect(page.locator("#checkVerdict")).to_have_text(f"shop.example: {verdict}")
        words = {"ok": "Works", "fail": "Problem", "skip": "Not tested"}
        rows = page.locator("#checkList li")
        pw.expect(rows).to_have_count(len(statuses))
        for i, status in enumerate(statuses):
            text = " ".join(rows.nth(i).inner_text().split())
            assert text == f"{words[status]} step{i}: info"
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        if statuses:
            print(page.locator("#checkReport").aria_snapshot())
        browser.close()


def test_shared_check_link_selects_country_code():
    cases = [
        ("store=shop.example&country=GB", "GB", "United Kingdom"),
        ("store=shop.example&country=in", "IN", "India"),
        ("store=shop.example&country=ZA", "ZA", "South Africa"),
        ("store=shop.example&country=USA", "US", "United States"),
        ("store=shop.example&country=1A", "US", "United States"),
        ("store=shop.example", "US", "United States"),
    ]

    def respond(route):
        if route.request.url.startswith("http://localhost/"):
            return route.fulfill(content_type="text/html", body=landing("localhost", True))
        route.continue_()

    with pw.sync_playwright() as p:
        browser = p.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
        page = browser.new_page(viewport={"width": 375, "height": 812})
        page.set_default_timeout(5000)
        page.route("**/*", respond)
        for query, expected_code, expected_name in cases:
            page.goto(f"http://localhost/?{query}#check")
            country = page.locator("#checkCountry")
            pw.expect(page.locator("#checkStore")).to_have_value("shop.example")
            pw.expect(country).to_have_value(expected_code)
            pw.expect(country.locator("option:checked")).to_have_text(expected_name)
        browser.close()


def test_store_check_downloads_the_completed_result_as_json():
    rows = [
        {"name": "profile", "status": "ok", "detail": "agents can connect"},
        {"name": "cart", "status": "fail", "detail": "Caf\u00e9 \u20b9499 \u6771\u4eac <b>refused</b>"},
        {"name": "sold-out", "status": "skip", "detail": "Search listed nothing sold out"},
    ]
    result = {"store": "shop.example", "country": "GB", "ok": False, "extra": "private",
              "checks": [{**row, "extra": "private"} for row in rows]}
    skipped = {**result, "checks": [rows[2]]}
    replies = [(200, result), (422, {"error": "shop.example answered HTTP 429."}), (200, skipped)]
    posts = []

    def respond(route):
        if route.request.method == "GET":
            return route.fulfill(content_type="text/html", body=landing("localhost", True))
        posts.append(route.request.url)
        status, body = replies.pop(0)
        route.fulfill(status=status, json=body)

    with pw.sync_playwright() as p:
        browser = p.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
        page = browser.new_page(viewport={"width": 375, "height": 812})
        page.set_default_timeout(5000)
        page.route("**/*", respond)
        page.goto("http://localhost/?store=shop.example&country=GB#check")
        button = page.locator("#downloadCheck")
        pw.expect(button).to_be_hidden()
        page.click("#runCheck")
        with page.expect_download() as info:
            button.click()
        assert info.value.suggested_filename == "sellable-check-shop.example-GB.json"
        report = json.loads(Path(info.value.path()).read_text(encoding="utf-8"))
        assert report == {"store": "shop.example", "country": "GB", "checks": rows}
        assert len(posts) == 1

        page.click("#runCheck")
        pw.expect(page.locator("#checkNotice")).to_contain_text("HTTP 429")
        pw.expect(button).to_be_hidden()
        assert button.evaluate("b => b.onclick === null")

        page.click("#runCheck")
        pw.expect(page.locator("#checkVerdict")).to_contain_text("no checks were run")
        pw.expect(button).to_be_hidden()
        assert len(posts) == 3
        browser.close()


def test_sample_csv_box_matches_the_other_code_boxes():
    with pw.sync_playwright() as p:
        browser = p.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
        page = browser.new_page()
        page.route("**/*", lambda route: route.fulfill(content_type="text/html", body=landing("localhost", True)))
        page.goto("http://localhost/")
        colours = """pre => [getComputedStyle(pre).color,
                             getComputedStyle(pre.closest('.code')).backgroundColor]"""
        csv = page.locator("#csv").evaluate(colours)
        assert csv == page.locator("#sdk").evaluate(colours)

        def luminance(colour):
            r, g, b = (int(v) / 255 for v in re.findall(r"\d+", colour)[:3])
            r, g, b = (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in (r, g, b))
            return 0.2126 * r + 0.7152 * g + 0.0722 * b

        dark, light = sorted(map(luminance, csv))
        assert (light + 0.05) / (dark + 0.05) >= 4.5  # WCAG AA for normal text
        browser.close()
