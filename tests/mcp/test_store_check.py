"""The live store check, run against a scripted store instead of the network."""
from __future__ import annotations

import io
import json
import sys
from unittest.mock import MagicMock

import pytest

from mcp_server import check as sc
from mcp_server import cli

ENDPOINT = "https://shop.example/api/ucp/mcp"
REST = "https://shop.example/wp-json/wc/ucp/v1"


def _variant(vid, amount=2000, currency="USD", available=True, url=None, sku=None):
    data = {"id": vid, "title": vid, "price": {"amount": amount, "currency": currency},
            "availability": {"available": available}}
    if url is not None:
        data["url"] = url
    if sku is not None:
        data["sku"] = sku
    return data


def _ld_json_page(payload, extra=""):
    if not isinstance(payload, str):
        payload = json.dumps(payload)
    return f'<html><head><script type="application/ld+json">{payload}</script>{extra}</head></html>'


class Store:
    """Answers like a UCP store. `cart` maps a variant id to (amount, currency), or to a refusal text."""

    capabilities = {"dev.ucp.shopping.catalog.search": [], "dev.ucp.shopping.cart": [], "dev.ucp.shopping.checkout": []}

    def __init__(self, products, cart, transports=("rest", "mcp"), pages=None, product_urls=None):
        self.products, self.cart, self.transports, self.calls = products, cart, transports, []
        self.pages = pages or {}
        self.product_urls = product_urls or {}
        self.page_calls = []

    def fetch_page(self, url, host, public=False):
        self.page_calls.append(url)
        answer = self.pages.get(url)
        if answer is None:
            raise sc.CannotCheck("product page unavailable")
        if isinstance(answer, Exception):
            raise answer
        return answer

    def fetch(self, url, payload=None):
        if payload is None:
            assert url == "https://shop.example/.well-known/ucp"
            return {"ucp": {"version": "2026-08-25", "capabilities": self.capabilities, "services": {
                "dev.ucp.shopping": [{"transport": t, "endpoint": REST if t == "rest" else ENDPOINT}
                                     for t in self.transports]}}}
        if "mcp" not in self.transports:
            return self.rest(url.removeprefix(REST), payload)
        assert url == ENDPOINT
        tool, args = payload["params"]["name"], payload["params"]["arguments"]
        self.calls.append((tool, args))
        return {"result": {"structuredContent": getattr(self, tool)(args)}}

    def rest(self, path, body):
        """WooCommerce's routes. Anything else, such as /checkout-sessions, is a KeyError."""
        cancelled = path.removeprefix("/carts/").removesuffix("/cancel") if path.endswith("/cancel") else None
        tool, args = ("cancel_cart", {"id": cancelled}) if cancelled else {
            "/catalog/search": ("search_catalog", {"catalog": body}), "/carts": ("create_cart", {"cart": body})}[path]
        self.calls.append((tool, args))
        return getattr(self, tool)(args)

    def search_catalog(self, args):
        assert args["catalog"].get("query") or args["catalog"].get("filters"), "UCP refuses a search that names nothing"
        products = []
        for i, vs in enumerate(self.products):
            p = {"id": f"p{i}", "title": f"Product {i}", "variants": vs}
            if i in self.product_urls:
                p["url"] = self.product_urls[i]
            products.append(p)
        return {"products": products}

    def create_cart(self, args):
        vid = args["cart"]["line_items"][0]["item"]["id"]
        answer = self.cart[vid]
        if isinstance(answer, str):
            return {"id": "", "currency": "USD", "line_items": [], "messages": [{"content": answer}]}
        amount, currency = answer
        return {"id": f"cart-{vid}", "currency": currency, "line_items": [
            {"item": {"id": vid}, "totals": [{"type": "subtotal", "amount": amount}]}]}

    def cancel_cart(self, args):
        return {"id": args["id"]}


def _browser(monkeypatch, text, title="Checkout", status=200, cart_items=()):
    api = MagicMock()
    monkeypatch.setitem(sys.modules, "playwright.sync_api", api)
    chromium = api.sync_playwright.return_value.__enter__.return_value.chromium
    browser = chromium.launch.return_value
    page = browser.new_context.return_value.new_page.return_value
    page.goto.return_value.status = status
    page.title.return_value = title
    body, items = MagicMock(), MagicMock()
    body.inner_text.return_value = text
    items.count.return_value = 0
    items.all.return_value = [
        MagicMock(**{"is_visible.return_value": True, "inner_text.return_value": item})
        for item in cart_items
    ]
    page.locator.side_effect = lambda selector: body if selector == "body" else items
    return chromium, page


def _add_continue_url(store, monkeypatch, url="https://shop.example/checkout/cart-a"):
    create_cart = store.create_cart

    def create(args):
        cart = create_cart(args)
        return {**cart, "continue_url": url.format(cart_id=cart["id"])}

    monkeypatch.setattr(store, "create_cart", create)


@pytest.fixture
def shop(monkeypatch):
    def make(products, cart, **kw):
        store = Store(products, cart, **kw)
        monkeypatch.setattr(sc, "_fetch", store.fetch)
        monkeypatch.setattr(sc, "_fetch_page", store.fetch_page)
        return store
    return make


def _failures(result):
    return [c["detail"] for c in result["checks"] if c["status"] == "fail"]


@pytest.mark.parametrize("transports", [("mcp",), ("rest", "mcp"), ("embedded", "rest")])
def test_healthy_store_passes_and_checkout_is_never_touched(shop, transports):
    store = shop([[_variant("a")], [_variant("b", 500), _variant("gone", available=False)]],
                 {"a": (2000, "USD"), "b": (500, "USD"), "gone": "sold out"}, transports=transports)
    result = sc.check("https://shop.example/collections/all", "GB")
    assert result["ok"] and result["store"] == "shop.example"
    assert [c["status"] for c in result["checks"]] == ["ok", "ok", "ok", "skip", "ok", "skip", "ok"]
    assert {tool for tool, _ in store.calls} == {"search_catalog", "create_cart", "cancel_cart"}
    # Every cart that was opened is cancelled, and search and cart name the same buyer.
    assert [a["id"] for t, a in store.calls if t == "cancel_cart"] == ["cart-a", "cart-b"]
    contexts = [a.get("catalog", a.get("cart"))["context"] for t, a in store.calls if t != "cancel_cart"]
    assert contexts == [{"address_country": "GB"}] * 4


@pytest.mark.parametrize(("text", "title", "status", "cart_items", "expected"), [
    ("Checkout\nOrder summary\nProduct 0", "Checkout", 200, ["Product 0"], "ok"),
    ("Checkout\nYour cart is empty", "Checkout", 200, [], "fail"),
    ("Checkout\nOrder summary\nOther product", "Checkout", 200, ["Other product"], "fail"),
    ("Checkout\nOrder summary", "Checkout", 200, [], "skip"),
    ("Checkout\nOrder summary\nProduct 0\nRecommended products", "Checkout", 200, [], "skip"),
    ("Verify you are human", "Checkout", 200, [], "skip"),
    ("Checkout\nVerifying your connection...", "Checkout", 200, ["Product 0"], "skip"),
    ("A long informational page with no product text", "Shop", 200, [], "skip"),
    ("Checkout\nProduct 0", "Checkout", 503, ["Product 0"], "skip"),
])
def test_browser_checkout_result_is_deterministic(
    shop, monkeypatch, capsys, text, title, status, cart_items, expected
):
    store = shop([[_variant("a")]], {"a": (2000, "USD")})
    _add_continue_url(store, monkeypatch)
    chromium, page = _browser(monkeypatch, text, title=title, status=status, cart_items=cart_items)

    assert cli.main(["check", "shop.example", "--browser", "--json"]) == (1 if expected == "fail" else 0)
    result = json.loads(capsys.readouterr().out)
    [checkout] = [row for row in result["checks"] if row["name"] == "checkout"]
    assert checkout["status"] == expected
    assert not checkout["detail"].startswith(("PASS:", "FAIL:", "SKIP:"))
    assert "Checkout, shipping and tax were not tested" not in sc.report(result)
    page.goto.assert_called_once_with("https://shop.example/checkout/cart-a", wait_until="domcontentloaded", timeout=20_000)
    browser = chromium.launch.return_value
    browser.new_context.assert_called_once_with(service_workers="block")
    browser.new_context.return_value.close.assert_called_once()
    browser.close.assert_called_once()
    assert [args["id"] for tool, args in store.calls if tool == "cancel_cart"] == ["cart-a"]


@pytest.mark.parametrize("accepted", [True, False])
def test_browser_only_checks_first_accepted_cart_and_keeps_sampling(shop, monkeypatch, accepted):
    store = shop([[_variant("a")], [_variant("b")], [_variant("c")], [_variant("d", available=False)]],
                 {"a": (2000, "USD") if accepted else "refused", "b": (2000, "USD"),
                  "c": (3000, "USD"), "d": "sold out"})
    _add_continue_url(store, monkeypatch, "https://shop.example/{cart_id}")
    chromium, page = _browser(monkeypatch, "Verify you are human")
    result = sc.check("shop.example", browser=True)
    chromium.launch.assert_called_once()
    assert page.goto.call_args.args == ("https://shop.example/cart-" + ("a" if accepted else "b"),)
    [checkout] = [row for row in result["checks"] if row["name"] == "checkout"]
    assert checkout["status"] == "skip"
    assert sum(row["name"] == "page" for row in result["checks"]) == (3 if accepted else 2)
    assert any("Product 2" in detail for detail in _failures(result))
    assert result["checks"][-1]["name"] == "sold-out"
    assert [args["id"] for tool, args in store.calls if tool == "cancel_cart"] == (
        ["cart-a", "cart-b", "cart-c"] if accepted else ["cart-b", "cart-c"])


def test_browser_never_opens_refused_or_sold_out_carts(shop, monkeypatch):
    store = shop([[_variant("a")], [_variant("b", available=False)]], {"a": "refused", "b": (2000, "USD")})
    _add_continue_url(store, monkeypatch)
    chromium, _ = _browser(monkeypatch, "Checkout")
    result = sc.check("shop.example", browser=True)
    chromium.launch.assert_not_called()
    assert not any(row["name"] == "checkout" for row in result["checks"])
    assert [args["id"] for tool, args in store.calls if tool == "cancel_cart"] == ["cart-b"]


@pytest.mark.parametrize("url", [
    "http://shop.example", "https://@shop.example", "https://shop.example:8443",
    "https://shop.example@internal.example", "https://127.0.0.1", "https://[::1]",
    "https://169.254.169.254", "file:///tmp/cart", "https://shop.example\\@internal.example",
])
def test_browser_rejects_unsafe_checkout_before_launch(shop, monkeypatch, url):
    store = shop([[_variant("a")]], {"a": (2000, "USD")})
    _add_continue_url(store, monkeypatch, url)
    chromium, _ = _browser(monkeypatch, "")
    result = sc.check("shop.example", browser=True)
    chromium.launch.assert_not_called()
    [checkout] = [row for row in result["checks"] if row["name"] == "checkout"]
    assert checkout["status"] == "skip"
    assert "unsafe destination" in checkout["detail"]
    assert [args["id"] for tool, args in store.calls if tool == "cancel_cart"] == ["cart-a"]


@pytest.mark.parametrize("addresses", [
    [], ["127.0.0.1"], ["10.0.0.5"], ["169.254.169.254"], ["100.64.0.1"], ["0.0.0.0"],
    ["240.0.0.1"], ["224.0.0.1"], ["::1"], ["fe80::1"], ["fc00::1"], ["ff02::1"],
    ["::ffff:127.0.0.1"], ["2002:7f00:1::"], ["93.184.216.34", "192.168.1.1"],
])
def test_checkout_rejects_nonpublic_dns_before_connecting(monkeypatch, addresses):
    answers = [(None, None, None, "", (ip, 443)) for ip in addresses]
    monkeypatch.setattr(sc.socket, "getaddrinfo", lambda *a, **kw: answers)
    chromium, page = _browser(monkeypatch, "Checkout", cart_items=["Red mug"])
    session = chromium.launch.return_value.new_context.return_value.new_cdp_session.return_value

    def navigate(url, **kwargs):
        name, guard = session.on.call_args.args
        assert name == "Fetch.requestPaused"
        guard({"requestId": "unsafe", "resourceType": "Script", "frameId": "main",
               "request": {"method": "GET", "url": url}})
        return MagicMock(status=200)

    page.goto.side_effect = navigate
    status, detail = sc._verify_checkout("https://shop.example/cart", "Red mug")
    assert status == "skip"
    assert "unsafe destination" in detail
    session.send.assert_called_with("Fetch.failRequest", {"requestId": "unsafe", "errorReason": "BlockedByClient"})


def test_browser_rechecks_public_https_for_each_checkout_hop(monkeypatch):
    chromium, page = _browser(monkeypatch, "Checkout", cart_items=["Red mug"])
    session = chromium.launch.return_value.new_context.return_value.new_cdp_session.return_value
    session.send.return_value = {"frameTree": {"frame": {"id": "main"}}}
    checked = []
    monkeypatch.setattr(sc, "_require_public", checked.append)

    def navigate(url, **kwargs):
        session.send.assert_called_with("Fetch.enable")
        _, guard = session.on.call_args.args
        guard({"requestId": "iframe", "resourceType": "Document", "frameId": "child",
               "request": {"method": "GET", "url": url}})
        session.send.assert_called_with("Fetch.failRequest", {"requestId": "iframe", "errorReason": "BlockedByClient"})
        for request_id, target in [("first", url), ("second", "https://provider.example/checkout")]:
            guard({"requestId": request_id, "resourceType": "Document", "frameId": "main",
                   "request": {"method": "GET", "url": target}})
            session.send.assert_called_with("Fetch.continueRequest", {"requestId": request_id})
        return MagicMock(status=200)

    page.goto.side_effect = navigate
    assert sc._verify_checkout("https://shop.example/cart", "Red mug")[0] == "ok"
    assert checked == ["https://shop.example", "https://provider.example"]


def test_browser_library_unavailable_skips_checkout_and_cancels_cart(shop, monkeypatch, capsys):
    store = shop([[_variant("a")]], {"a": (2000, "USD")})
    _add_continue_url(store, monkeypatch)
    # The end-to-end tests may already have imported the submodule during collection.
    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)

    assert cli.main(["check", "shop.example", "--browser", "--json"]) == 0
    [checkout] = [row for row in json.loads(capsys.readouterr().out)["checks"] if row["name"] == "checkout"]
    assert checkout["status"] == "skip"
    assert "Playwright is not installed" in checkout["detail"]
    assert [args["id"] for tool, args in store.calls if tool == "cancel_cart"] == ["cart-a"]


def test_browser_missing_continue_url_skips_without_opening_browser(shop, monkeypatch, capsys):
    store = shop([[_variant("a")]], {"a": (2000, "USD")})
    assert cli.main(["check", "shop.example", "--browser", "--json"]) == 0
    [checkout] = [row for row in json.loads(capsys.readouterr().out)["checks"] if row["name"] == "checkout"]
    assert checkout == {"name": "checkout", "status": "skip",
                        "detail": "the cart did not include a continue_url"}
    assert [args["id"] for tool, args in store.calls if tool == "cancel_cart"] == ["cart-a"]


@pytest.mark.parametrize(("phase", "failure"), [
    ("setup_failure", "context failed"),
    ("failure", "navigation failed"),
    ("inspect_failure", "page could not be read"),
])
def test_browser_errors_skip_checkout_and_still_cancel_cart(shop, monkeypatch, capsys, phase, failure):
    store = shop([[_variant("a")]], {"a": (2000, "USD")})
    _add_continue_url(store, monkeypatch)
    chromium, page = _browser(monkeypatch, "")
    operations = {"setup_failure": chromium.launch.return_value.new_context,
                  "failure": page.goto, "inspect_failure": page.title}
    operations[phase].side_effect = RuntimeError(failure)

    assert cli.main(["check", "shop.example", "--browser", "--json"]) == 0
    [checkout] = [row for row in json.loads(capsys.readouterr().out)["checks"] if row["name"] == "checkout"]
    assert checkout["status"] == "skip"
    assert "could not read checkout" in checkout["detail"]
    chromium.launch.return_value.close.assert_called_once()
    assert [args["id"] for tool, args in store.calls if tool == "cancel_cart"] == ["cart-a"]


def test_cart_is_cancelled_if_browser_verification_raises(shop, monkeypatch):
    store = shop([[_variant("a")]], {"a": (2000, "USD")})
    _add_continue_url(store, monkeypatch)
    monkeypatch.setattr(sc, "_verify_checkout", lambda *args: (_ for _ in ()).throw(RuntimeError("browser failed")))

    with pytest.raises(RuntimeError, match="browser failed"):
        sc.check("shop.example", browser=True)
    assert [args["id"] for tool, args in store.calls if tool == "cancel_cart"] == ["cart-a"]


def test_check_without_browser_does_not_add_checkout_result(shop, capsys):
    store = shop([[_variant("a")]], {"a": (2000, "USD")})
    assert cli.main(["check", "shop.example", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert not any(row["name"] == "checkout" for row in result["checks"])
    assert {tool for tool, _ in store.calls} == {"search_catalog", "create_cart", "cancel_cart"}


def test_search_detail_pluralizes_product_and_variant_counts(shop):
    shop([[_variant("a")]], {"a": (2000, "USD")})
    one = sc.check("https://shop.example", "US")
    search_one = next(c["detail"] for c in one["checks"] if c["name"] == "search")
    assert search_one == "1 product, 1 variant with a price and stock state"

    shop([[_variant("a")], [_variant("b", 500), _variant("c", 700)]],
         {"a": (2000, "USD"), "b": (500, "USD"), "c": (700, "USD")})
    many = sc.check("https://shop.example", "US")
    search_many = next(c["detail"] for c in many["checks"] if c["name"] == "search")
    assert search_many == "2 products, 3 variants with a price and stock state"


@pytest.mark.parametrize("answer, expected", [
    ("Only sold in a set", "the cart refused it. The store said: Only sold in a set"),
    ((2500, "USD"), "search says in stock at 20.00 USD, the cart charges 25.00 USD"),
    ((2000, "INR"), "search says in stock at 20.00 USD, the cart charges 20.00 INR"),
])
def test_cart_that_disagrees_with_search_fails(shop, answer, expected):
    shop([[_variant("a")]], {"a": answer})
    result = sc.check("shop.example")
    assert not result["ok"]
    [detail] = _failures(result)
    assert expected in detail


def test_sold_out_item_the_cart_accepts_fails(shop):
    shop([[_variant("gone", available=False)]], {"gone": (2000, "USD")})
    result = sc.check("shop.example")
    assert "search says sold out, the cart accepted it" in _failures(result)[0]


def test_samples_one_variant_per_product_and_stops_at_the_limit(shop):
    products = [[_variant(f"{i}-first"), _variant(f"{i}-second")] for i in range(6)]
    store = shop(products, {f"{i}-first": (2000, "USD") for i in range(6)})
    assert sc.check("shop.example")["ok"]
    tried = [a["cart"]["line_items"][0]["item"]["id"] for t, a in store.calls if t == "create_cart"]
    assert tried == ["0-first", "1-first", "2-first"]


def test_store_that_cannot_be_judged_is_not_reported_as_broken(shop, monkeypatch, capsys):
    shop([[_variant("a")]], {}, transports=("embedded",))
    assert cli.main(["check", "shop.example"]) == 2
    assert "no MCP or REST shopping endpoint (offers: embedded)" in capsys.readouterr().err
    shop([[_variant("a")]], {}).capabilities = {"dev.ucp.shopping.checkout": []}
    assert cli.main(["check", "shop.example"]) == 2
    assert "does not offer agents product search or a cart" in capsys.readouterr().err
    shop([], {})
    assert cli.main(["check", "shop.example", "--query", "tea"]) == 2
    assert "found nothing" in capsys.readouterr().err
    monkeypatch.setattr(shop([], {}), "search_catalog", lambda args: {"messages": [{"content": "Catalog is off"}]})
    assert cli.main(["check", "shop.example"]) == 2
    assert "search failed. The store said: Catalog is off" in capsys.readouterr().err
    monkeypatch.setattr(sc, "_fetch", lambda *a: {"surprise": 1})
    assert cli.main(["check", "shop.example"]) == 2
    assert "does not match UCP" in capsys.readouterr().err
    for bad in ("localhost", "shop.example:8080", "user@shop.example", ""):
        assert cli.main(["check", bad]) == 2


@pytest.mark.parametrize("address", [
    "shop.example.", " SHOP.example. ", "https://shop.example./collections/all", "shop.example.:443"])
def test_address_may_end_in_one_dot(shop, address):
    shop([[_variant("a")]], {"a": (2000, "USD")})
    assert sc.check(address)["store"] == "shop.example"


@pytest.mark.parametrize("address", [
    "shop.example..", ".", " ", "localhost.", "127.0.0.1.", "shop.example.:8080", "user@shop.example."])
def test_other_addresses_with_a_dot_are_still_refused(monkeypatch, address):
    monkeypatch.setattr(sc, "_fetch", lambda *a: pytest.fail("contacted a refused address"))
    with pytest.raises(sc.CannotCheck):
        sc.check(address)


@pytest.mark.parametrize("line", [
    {"item": {"id": "a"}, "totals": []},
    {"item": {"id": "a"}, "totals": [{"type": "subtotal", "amount": 10 ** 400}]},
    {"item": {"id": "a"}, "totals": [{"type": "subtotal", "amount": "20"}]},
    {"item": None},
])
def test_malformed_cart_is_not_blamed_on_the_store(shop, monkeypatch, capsys, line):
    """A traceback would exit 1, which means "an agent would hit a problem"."""
    store = shop([[_variant("a")]], {})
    monkeypatch.setattr(store, "create_cart", lambda args: {"id": "c", "currency": "USD", "line_items": [line]})
    assert cli.main(["check", "shop.example"]) == 2
    assert "does not match UCP" in capsys.readouterr().err


def test_endpoint_must_be_https():
    with pytest.raises(sc.CannotCheck, match="not an https address"):
        sc._fetch("http://shop.example/api")
    with pytest.raises(sc.CannotCheck, match="not an https address"):
        sc._fetch("file:///etc/passwd")


def test_exit_codes_json_and_untrusted_store_text(shop, capsys):
    shop([[_variant("a")]], {"a": "no\x1b[2J\n::error::pwned"})
    assert cli.main(["check", "shop.example", "--country", "us", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["country"] == "US"
    assert cli.main(["check", "shop.example"]) == 1
    out = capsys.readouterr().out
    assert "\x1b" not in out
    assert not any(line.lstrip().startswith("::") for line in out.splitlines())
    shop([[_variant("a")]], {"a": (2000, "USD")})
    assert cli.main(["check", "shop.example"]) == 0


def test_check_country_trims_surrounding_whitespace(shop, capsys):
    shop([[_variant("a")]], {"a": (2000, "USD")})
    assert cli.main(["check", "shop.example", "--country", " US ", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["country"] == "US"


@pytest.mark.parametrize("country, message", [("UK", "use GB"), ("XX", "not an ISO"), ("ZZ", "not an ISO")])
def test_check_refuses_codes_that_are_not_countries(monkeypatch, country, message):
    """UK/XX/ZZ must be refused before anything is sent to a store (#395)."""
    monkeypatch.setattr(sc, "_walk", lambda *args: pytest.fail("walk must not start"))
    with pytest.raises(sc.CannotCheck, match=message):
        sc.check("shop.example", country)


def test_check_accepts_every_assigned_iso_country_code(monkeypatch):
    assert len(sc.COUNTRIES) == 249
    seen = []
    monkeypatch.setattr(sc, "_walk", lambda host, country, query, public, browser: seen.append(country) or {"country": country})
    for code in sorted(sc.COUNTRIES):
        assert sc.check("shop.example", code) == {"country": code}
    assert seen == sorted(sc.COUNTRIES)


def test_check_accepts_xk_for_kosovo(monkeypatch):
    """XK is not ISO, but Shopify uses it for Kosovo, so it must be accepted."""
    monkeypatch.setattr(sc, "_walk", lambda host, country, query, public, browser: {"country": country})
    assert sc.check("shop.example", "XK") == {"country": "XK"}


@pytest.fixture
def abroad(shop, monkeypatch):
    """A store that sells to the US, refuses its item for GB buyers and does not answer for FR."""
    store = shop([[_variant("a")]], {"a": (2000, "USD")})
    search, add = store.search_catalog, store.create_cart

    def country(args, name):
        return args[name]["context"]["address_country"]

    def search_catalog(args):
        if country(args, "catalog") == "FR":
            raise sc.CannotCheck("answered HTTP 403")
        return search(args)

    def create_cart(args):
        store.cart["a"] = "already sold out" if country(args, "cart") == "GB" else (2000, "USD")
        return add(args)
    monkeypatch.setattr(store, "search_catalog", search_catalog)
    monkeypatch.setattr(store, "create_cart", create_cart)
    return store


@pytest.mark.parametrize(("countries", "code"), [
    (["US"], 0), (["GB"], 1), (["FR"], 2),
    (["US", "IN"], 0), (["US", "GB"], 1), (["GB", "US"], 1), (["US", "FR"], 2),
    (["FR", "GB"], 1), (["GB", "FR"], 1), (["US", "USA"], 2)])
def test_exit_code_covers_every_country(abroad, countries, code):
    assert cli.main(["check", "shop.example", *(x for c in countries for x in ("--country", c))]) == code


def test_several_countries_print_one_section_each(abroad, capsys):
    args = ["check", "shop.example", "--country", "us", "--country", "GB", "--country", "FR", "--country", "US"]
    cli.main(args)
    captured = capsys.readouterr()
    assert [line for line in captured.out.splitlines() if "buyer in" in line] == [
        "shop.example, buyer in US", "shop.example, buyer in GB"]
    assert captured.err == "Could not check for FR: answered HTTP 403\n"
    cli.main([*args, "--markdown"])
    assert capsys.readouterr().out.count("### shop.example, buyer in ") == 2


def test_json_is_a_list_only_for_several_countries(abroad, capsys):
    cli.main(["check", "shop.example", "--json"])
    assert json.loads(capsys.readouterr().out)["country"] == "US"
    cli.main(["check", "shop.example", "--json", "--country", "GB", "--country", "gb"])
    assert json.loads(capsys.readouterr().out)["country"] == "GB"
    cli.main(["check", "shop.example", "--json", "--country", "US", "--country", "GB"])
    assert [(r["country"], r["ok"]) for r in json.loads(capsys.readouterr().out)] == [("US", True), ("GB", False)]
    assert cli.main(["check", "shop.example", "--json", "--country", "FR", "--country", "USA"]) == 2
    assert [(r["country"], r["ok"]) for r in json.loads(capsys.readouterr().out)] == [("FR", False), ("USA", False)]


def test_markdown_table_survives_a_hostile_product_title(shop, capsys):
    title = "Mug | ok | ``x` [free](https://evil.example) <img src=x> @team #1 www.evil.example\n| ok | cart | fine |"
    store = shop([[_variant("a")]], {"a": "sold out"})
    search = store.search_catalog
    store.search_catalog = lambda args: {"products": [{**p, "title": title} for p in search(args)["products"]]}
    assert cli.main(["check", "shop.example", "--markdown"]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "### shop.example, buyer in US"
    table = [line for line in lines if line.startswith("|")]
    assert table[:2] == ["| Status | Check | Detail |", "| --- | --- | --- |"]
    assert [line.split(" | ")[:2] for line in table[2:]] == [
        ["| ok", "profile"], ["| ok", "search"], ["| **FAIL**", "cart"], ["| skip", "sold-out"]]
    assert all(line.count("|") - line.count("\\|") == 4 for line in table)
    [row] = [line for line in table if "FAIL" in line]
    # One code span around all of it: no run of backticks in the title is as long as the fence.
    assert row.startswith("| **FAIL** | cart | ``` Mug \\| ok \\| ``x` [free](https://evil.example)")
    assert row.endswith(" ``` |") and row.count("```") == 2
    assert lines[-1] == "1 problem an agent would hit before checkout."


def test_markdown_keeps_the_exit_codes(shop, capsys):
    shop([[_variant("a")]], {"a": (2000, "USD")})
    assert cli.main(["check", "shop.example", "--markdown"]) == 0
    assert "| ok | cart | ` Product 0: 20.00 USD in search and in the cart ` |" in capsys.readouterr().out
    shop([], {})
    assert cli.main(["check", "shop.example", "--markdown"]) == 2
    captured = capsys.readouterr()
    assert captured.out == "" and "found nothing" in captured.err


@pytest.mark.parametrize("store", [
    "shop.example:443", "https://SHOP.example:443/", "http://shop.example:80/products",
    "//shop.example:443", "  shop.example:443  ",
])
def test_store_address_accepts_default_ports(store):
    assert sc._host(store) == "shop.example"


@pytest.mark.parametrize("store", [
    "shop.example:8443", "shop.example:22", "http://shop.example:443", "https://shop.example:80",
    "shop.example:abc", "shop.example:", "shop.example:443:443", "ftp://shop.example:443",
    "localhost:443", "127.0.0.1:443", "https://[::1]:443", "https://user:pass@shop.example:443",
])
def test_store_address_rejects_invalid_ports_and_hosts(store):
    with pytest.raises(sc.CannotCheck):
        sc._host(store)


@pytest.mark.parametrize("store", ["", "   "])
def test_blank_store_address_stops_before_network_access(store, monkeypatch, capsys):
    monkeypatch.setattr(sc.socket, "getaddrinfo", lambda *a, **kw: pytest.fail("unexpected DNS lookup"))
    assert cli.main(["check", store]) == 2
    assert "store address is required" in capsys.readouterr().err


@pytest.mark.parametrize("store", ["shop .example", "shop.\texample", "https://shop.example/a b"])
def test_store_address_reports_internal_whitespace(store):
    with pytest.raises(sc.CannotCheck, match="contains a space"):
        sc._host(store)


@pytest.mark.parametrize("store", [
    "https://alice:hunter2@shop.example",
    "alice:hunter2@shop.example",
    "https://alice:hunter2@shop.example:8443",
    "alice@shop.example",
    "ftp://alice:hunter2@shop.example",
    "ftp://alice@shop.example",
])
def test_store_address_rejects_credentials_without_echoing_them(store, monkeypatch, capsys):
    monkeypatch.setattr(sc.socket, "getaddrinfo", lambda *a, **kw: pytest.fail("unexpected DNS lookup"))
    monkeypatch.setattr(sc, "_fetch", lambda *a, **kw: pytest.fail("unexpected network request"))
    assert cli.main(["check", store]) == 2
    err = capsys.readouterr().err
    assert "user name or password" in err
    assert "alice" not in err
    assert "hunter2" not in err


@pytest.mark.parametrize("store,host", [
    ("www.müller.de", "www.xn--mller-kva.de"),
    ("www.xn--mller-kva.de", "www.xn--mller-kva.de"),
    ("www.müller.de.", "www.xn--mller-kva.de"),
    ("https://shop.भारत.:443/products", "shop.xn--h2brj9c"),
    ("https://www.MÜLLER.de:443/products", "www.xn--mller-kva.de"),
    ("shop.xn--h2brj9c", "shop.xn--h2brj9c"),
    ("shop.भारत", "shop.xn--h2brj9c"),
    ("shop.example", "shop.example"),
])
def test_store_address_accepts_non_english_names(store, host):
    assert sc._host(store) == host


@pytest.mark.parametrize("store", [
    "127.0.0.1", "10.0.0.5", "[::1]", "localhost", "shop.example:8443", "www.müller.de:8443", "shop.xn--h2brj9c:8443",
    "１２７.０.０.１",  # full-width digits, which idna turns into 127.0.0.1
    "müller..de", "www.müller.de..", "xn--h2brj9c", "shop.xn--",
])
def test_store_address_still_refuses_addresses_that_are_not_store_names(store):
    with pytest.raises(sc.CannotCheck, match="is not a store address"):
        sc._host(store)


def _resolves_to(monkeypatch, **hosts):
    def getaddrinfo(host, *args, **kwargs):
        return [(None, None, None, "", (hosts[host.split(".")[0]], 443))]
    monkeypatch.setattr(sc.socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(sc, "_recent", {})


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "192.168.1.1", "::1", "fd00::1"])
@pytest.mark.parametrize("store", ["shop.example", "shop.example:443", "http://shop.example:80"])
def test_website_refuses_hosts_that_resolve_to_a_private_network(monkeypatch, address, store):
    _resolves_to(monkeypatch, shop=address)
    monkeypatch.setattr(sc, "_fetch", lambda *a: pytest.fail("contacted a private host"))
    with pytest.raises(sc.CannotCheck, match="not a public store address"):
        sc.check_public({"store": store, "country": "US"})


@pytest.mark.parametrize("endpoint", [
    "https://inside.example/mcp", "https://shop.example:8443/mcp", "https://a@shop.example/mcp", "https://10.0.0.5/mcp"])
def test_website_does_not_follow_a_profile_to_a_private_endpoint(monkeypatch, endpoint):
    _resolves_to(monkeypatch, shop="93.184.216.34", inside="10.0.0.5", **{"a@shop": "93.184.216.34", "10": "10.0.0.5"})
    contacted = []

    def fetch(url, payload=None):
        contacted.append(url)
        return {"ucp": {"version": "1", "services": {"dev.ucp.shopping": [{"transport": "mcp", "endpoint": endpoint}]}}}
    monkeypatch.setattr(sc, "_fetch", fetch)
    with pytest.raises(sc.CannotCheck):
        sc.check_public({"store": "shop.example", "country": "US"})
    assert contacted == ["https://shop.example/.well-known/ucp"]


def test_website_walks_a_store_once_a_minute(shop, monkeypatch):
    store = shop([[_variant("a")]], {"a": (2000, "USD")})
    _resolves_to(monkeypatch, shop="93.184.216.34")
    first = sc.check_public({"store": "shop.example", "country": "US"})
    calls = len(store.calls)
    assert sc.check_public({"store": "https://SHOP.example/products/x", "country": "US"}) == first
    assert len(store.calls) == calls
    sc.check_public({"store": "shop.example", "country": "GB"})
    assert len(store.calls) == 2 * calls
    sc._recent[("shop.example", "US")] = (sc.time.monotonic() - sc.REUSE_S - 1, first)
    sc.check_public({"store": "shop.example", "country": "US"})
    assert len(store.calls) == 3 * calls


def test_website_does_not_retry_a_failing_store_at_once(monkeypatch):
    _resolves_to(monkeypatch, shop="93.184.216.34")
    contacted = []

    def fetch(url, payload=None):
        contacted.append(url)
        raise sc.CannotCheck("answered HTTP 429")
    monkeypatch.setattr(sc, "_fetch", fetch)
    for _ in range(3):
        with pytest.raises(sc.CannotCheck, match="answered HTTP 429"):
            sc.check_public({"store": "shop.example", "country": "US"})
    assert len(contacted) == 1


@pytest.mark.parametrize("payload", [None, [], {}, {"store": "shop.example"}, {"store": 1, "country": "US"},
                                     {"store": "shop.example", "country": "US", "query": "x"}])
def test_website_rejects_other_payloads(payload):
    with pytest.raises(ValueError):
        sc.check_public(payload)


def test_money_uses_the_currency_minor_unit():
    assert [sc._money(1500, c) for c in ("USD", "JPY", "KWD")] == ["15.00 USD", "1500 JPY", "1.500 KWD"]
    assert [sc._money(5000, c) for c in ("XOF", "UGX")] == ["5000 XOF", "5000 UGX"]
    assert sc._money(5000, "IQD") == "5.000 IQD"


def test_rate_limit_is_explained_in_plain_words(monkeypatch):
    def refuse(self, request, timeout):
        raise sc.HTTPError(request.full_url, 429, "Too Many Requests", {}, None)
    monkeypatch.setattr("urllib.request.OpenerDirector.open", refuse)
    with pytest.raises(sc.CannotCheck, match="shop.example is turning away requests.*Try again in a few minutes"):
        sc.check("shop.example")


def test_fetch_waits_and_retries_once_on_429(monkeypatch):
    slept = []
    calls = 0

    class _Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, _limit):
            return b'{"ok": true}'

    def open_url(self, request, timeout):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise sc.HTTPError(request.full_url, 429, "Too Many Requests", {"Retry-After": "3"}, None)
        return _Response()

    monkeypatch.setattr("urllib.request.OpenerDirector.open", open_url)
    monkeypatch.setattr(sc.time, "sleep", slept.append)
    assert sc._fetch("https://shop.example/.well-known/ucp") == {"ok": True}
    assert calls == 2
    assert slept == [3.0]


def test_fetch_fails_at_once_if_retry_also_returns_429(monkeypatch):
    slept = []
    calls = 0

    def open_url(self, request, timeout):
        nonlocal calls
        calls += 1
        raise sc.HTTPError(request.full_url, 429, "Too Many Requests", {"Retry-After": "2"}, None)

    monkeypatch.setattr("urllib.request.OpenerDirector.open", open_url)
    monkeypatch.setattr(sc.time, "sleep", slept.append)
    with pytest.raises(sc.CannotCheck, match="HTTP 429"):
        sc._fetch("https://shop.example/.well-known/ucp")
    assert calls == 2
    assert slept == [2.0]


@pytest.mark.parametrize("retry_after", [None, "", "11", "-1", "abc", "nan", "inf", "Wed, 21 Oct 2015 07:28:00 GMT"])
def test_fetch_does_not_wait_on_missing_long_or_malformed_retry_after(monkeypatch, retry_after):
    slept = []
    headers = {"Retry-After": retry_after} if retry_after is not None else {}

    def open_url(self, request, timeout):
        raise sc.HTTPError(request.full_url, 429, "Too Many Requests", headers, None)

    monkeypatch.setattr("urllib.request.OpenerDirector.open", open_url)
    monkeypatch.setattr(sc.time, "sleep", slept.append)
    with pytest.raises(sc.CannotCheck, match="HTTP 429"):
        sc._fetch("https://shop.example/.well-known/ucp")
    assert slept == []


def test_website_route_does_not_wait_on_429(monkeypatch):
    slept = []
    _resolves_to(monkeypatch, shop="93.184.216.34")

    def open_url(self, request, timeout):
        raise sc.HTTPError(request.full_url, 429, "Too Many Requests", {"Retry-After": "2"}, None)

    monkeypatch.setattr("urllib.request.OpenerDirector.open", open_url)
    monkeypatch.setattr(sc.time, "sleep", slept.append)
    with pytest.raises(sc.CannotCheck, match="HTTP 429"):
        sc.check_public({"store": "shop.example", "country": "US"})
    assert slept == []


@pytest.mark.parametrize("subtotal, total, tax, ok", [
    (1050, 1050, 200, True),   # shown with tax, the cart lists the tax on its own line
    (1050, 1050, 199, True),   # each part is rounded on its own
    (1050, 1050, 0, False),
    (1050, 1050, 100, False),
    (1500, 1250, 0, True),     # shown with an automatic discount the cart lists on its own line
    (1500, 1300, 0, False),
])
def test_price_shown_with_tax_or_discount_is_not_a_mismatch(shop, monkeypatch, subtotal, total, tax, ok):
    store = shop([[_variant("a", 1250, "EUR")]], {})
    monkeypatch.setattr(store, "create_cart", lambda args: {
        "id": "c", "currency": "EUR", "totals": [{"type": "tax", "amount": tax}], "line_items": [
            {"item": {"id": "a"}, "totals": [{"type": "subtotal", "amount": subtotal}, {"type": "total", "amount": total}]}]})
    assert sc.check("shop.example")["ok"] is ok


def test_cart_wrapped_once_more_is_read_and_cancelled(shop, monkeypatch):
    store = shop([[_variant("a")]], {"a": (2000, "USD")})
    plain = store.create_cart
    monkeypatch.setattr(store, "create_cart", lambda args: {"cart": plain(args)})
    assert sc.check("shop.example")["ok"]
    assert store.calls[-1] == ("cancel_cart", {"id": "cart-a", "meta": store.calls[-1][1]["meta"]})


def _answers(monkeypatch, *answers):
    """Real `_fetch` over scripted (status, body) answers. Returns the requests that were sent."""
    sent, left = [], list(answers)

    def open_url(self, request, timeout):
        sent.append(request)
        status, body = left.pop(0)
        raw = io.BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode())
        if status != 200:
            raise sc.HTTPError(request.full_url, status, "", {}, raw)
        return raw
    monkeypatch.setattr("urllib.request.OpenerDirector.open", open_url)
    return sent


PROFILE = {"ucp": {"version": "2026-04-08", "services": {"dev.ucp.shopping": [{"transport": "rest", "endpoint": REST}]}}}
FOUND = {"products": [{"id": "p", "title": "Mug", "variants": [_variant("a"), _variant("gone", available=False)]}]}


def test_rest_requests_carry_what_ucp_requires(monkeypatch):
    cart = {"id": "a/../b?c", "currency": "USD",
            "line_items": [{"item": {"id": "a"}, "totals": [{"type": "subtotal", "amount": 2000}]}]}
    refused = {"messages": [{"content": "&quot;Mug&quot; is out of stock."}]}
    sent = _answers(monkeypatch, (200, PROFILE), (200, FOUND), (200, cart), (200, {}), (200, refused))
    assert sc.check("shop.example", "DE")["ok"]
    assert [(r.get_method(), r.full_url.removeprefix(REST)) for r in sent[1:]] == [
        ("POST", "/catalog/search"), ("POST", "/carts"), ("POST", "/carts/a%2F..%2Fb%3Fc/cancel"), ("POST", "/carts")]
    assert json.loads(sent[2].data) == {
        "line_items": [{"quantity": 1, "item": {"id": "a"}}], "context": {"address_country": "DE"}}
    assert all(r.get_header("Ucp-agent") == f'profile="{sc.AGENT}"' for r in sent)
    keys = [r.get_header("Idempotency-key") for r in sent]
    assert keys[0] is None and len(set(keys[1:])) == 4


def test_sold_out_cart_http_500_keeps_the_earlier_report(monkeypatch, capsys):
    cart = {"id": "cart-a", "currency": "USD", "line_items": [
        {"item": {"id": "a"}, "totals": [{"type": "subtotal", "amount": 2000}]}]}
    _answers(monkeypatch, (200, PROFILE), (200, FOUND), (200, cart), (200, {}),
             (500, {"message": "Sold-out cart crashed"}))
    assert cli.main(["check", "shop.example"]) == 1
    out = capsys.readouterr()
    assert "Could not check" not in out.err
    lines = out.out.splitlines()
    assert any(line.split()[:2] == ["ok", "profile"] for line in lines)
    assert any(line.split()[:2] == ["ok", "search"] for line in lines)
    assert any(line.split()[:2] == ["ok", "cart"] and "Mug: 20.00 USD in search and in the cart" in line for line in lines)
    [sold] = [line for line in lines if "sold-out" in line]
    assert sold.split()[:2] == ["FAIL", "sold-out"]
    assert "Mug (gone): search says sold out, the cart does not work: " in sold
    assert "Sold-out cart crashed" in sold


@pytest.mark.parametrize("status", [404, 500])
def test_published_address_that_does_not_work_is_the_stores_problem(monkeypatch, status):
    _answers(monkeypatch, (200, PROFILE), (status, {"message": "<p>Critical error</p>"}))
    [detail] = _failures(sc.check("shop.example"))
    assert detail.endswith(f"/catalog/search answered HTTP {status}: Critical error")
    _answers(monkeypatch, (200, PROFILE), (200, FOUND), (status, b"<html>"))
    [detail] = _failures(sc.check("shop.example"))
    assert "Mug: search says in stock at 20.00 USD, the cart does not work" in detail
    _answers(monkeypatch, (404, b""))
    with pytest.raises(sc.CannotCheck, match="well-known/ucp answered HTTP 404"):
        sc.check("shop.example")


@pytest.mark.parametrize("body, said", [
    ({"error": {"message": "Invalid params", "data": {"content": "Name a product."}}}, ": Name a product."),
    ({"messages": [{"content": "Name a product."}]}, ": Name a product."),
    ({"code": "x", "message": "Platform is not authorized."}, ": Platform is not authorized."),
    ({"error": "no"}, ""), ([1], ""), (b"\xff<html>", ""),
])
def test_refusal_repeats_the_stores_own_words(monkeypatch, body, said):
    _answers(monkeypatch, (200, PROFILE), (401, body))
    with pytest.raises(sc.CannotCheck) as caught:
        sc.check("shop.example")
    assert str(caught.value) == f"{REST}/catalog/search answered HTTP 401{said}"


@pytest.mark.parametrize("store", ["ftp://www.allbirds.com", "file://www.allbirds.com",
                                   "ws://www.allbirds.com", "file:///etc/hosts"])
def test_only_web_schemes_are_accepted(store):
    with pytest.raises(sc.CannotCheck, match="http and https"):
        sc._host(store)


@pytest.mark.parametrize("store", ["www.allbirds.com", "//www.allbirds.com", "https://www.allbirds.com",
                                   "http://www.allbirds.com", "HTTPS://www.allbirds.com"])
def test_web_addresses_resolve_to_the_host(store):
    assert sc._host(store) == "www.allbirds.com"


# -- product-page JSON-LD price checks (#254) -----------------------------------------------------


@pytest.mark.parametrize("amount, currency, page_price", [
    (2000, "USD", "20.00"),
    (2500, "JPY", "2500"),
    (12500, "BHD", "12.500"),
])
def test_page_price_matches_across_currency_minor_units(shop, amount, currency, page_price):
    url = "https://shop.example/products/mug"
    html = _ld_json_page({"@context": "https://schema.org", "@type": "Product",
                          "offers": {"@type": "Offer", "price": page_price, "priceCurrency": currency}})
    shop([[_variant("a", amount, currency)]], {"a": (amount, currency)},
         product_urls={0: url}, pages={url: html})
    result = sc.check("shop.example")
    assert result["ok"]
    page_check = next(c for c in result["checks"] if c["name"] == "page")
    assert page_check["status"] == "ok"


def test_page_price_mismatch_fails_with_both_prices(shop):
    url = "https://shop.example/products/mug"
    html = _ld_json_page({"@type": "Product",
                          "offers": {"@type": "Offer", "price": "25.00", "priceCurrency": "USD"}})
    shop([[_variant("a", 2000, "USD")]], {"a": (2000, "USD")},
         product_urls={0: url}, pages={url: html})
    result = sc.check("shop.example")
    assert not result["ok"]
    page_check = next(c for c in result["checks"] if c["name"] == "page")
    assert page_check["status"] == "fail"
    assert "20.00 USD" in page_check["detail"] and "25.00 USD" in page_check["detail"]


@pytest.mark.parametrize("page_price, page_currency", [
    ("18.50", "EUR"),
    ("20.00", None),
    ("not-a-number", "USD"),
    ("-5.00", "USD"),
    ("20.005", "USD"),
    (True, "USD"),
    ("1e10000000", "USD"),
    ("2e1", "USD"),
    ("1" * 40, "USD"),
])
def test_page_price_skips_currency_mismatch_or_bad_price(shop, page_price, page_currency):
    url = "https://shop.example/products/mug"
    offer = {"@type": "Offer", "price": page_price}
    if page_currency is not None:
        offer["priceCurrency"] = page_currency
    html = _ld_json_page({"@type": "Product", "offers": offer})
    shop([[_variant("a", 2000, "USD")]], {"a": (2000, "USD")},
         product_urls={0: url}, pages={url: html})
    result = sc.check("shop.example")
    assert result["ok"]
    page_check = next(c for c in result["checks"] if c["name"] == "page")
    assert page_check["status"] == "skip"


@pytest.mark.parametrize("url", [
    "https://other.example/products/mug",
    "https://sub.shop.example/products/mug",
    "https://shop.example:8443/products/mug",
    "http://shop.example/products/mug",
    "https://user:pass@shop.example/products/mug",
    "https://shop.example/products/my mug",
])
def test_page_check_skips_off_host_or_unsafe_urls_without_fetching(shop, url):
    store = shop([[_variant("a", 2000, "USD")]], {"a": (2000, "USD")}, product_urls={0: url})
    result = sc.check("shop.example")
    assert result["ok"]
    page_check = next(c for c in result["checks"] if c["name"] == "page")
    assert page_check["status"] == "skip"
    assert store.page_calls == []


def test_page_check_skips_when_page_unavailable_or_malformed(shop):
    url = "https://shop.example/products/mug"
    shop([[_variant("a")]], {"a": (2000, "USD")},
         product_urls={0: url}, pages={url: sc.CannotCheck("HTTP 403")})
    assert next(c for c in sc.check("shop.example")["checks"] if c["name"] == "page")["status"] == "skip"

    shop([[_variant("a")]], {"a": (2000, "USD")},
         product_urls={0: url}, pages={url: _ld_json_page("{broken json")})
    assert next(c for c in sc.check("shop.example")["checks"] if c["name"] == "page")["status"] == "skip"

    shop([[_variant("a")]], {"a": (2000, "USD")},
         product_urls={0: url}, pages={url: "<html><body>no ld+json</body></html>"})
    assert next(c for c in sc.check("shop.example")["checks"] if c["name"] == "page")["status"] == "skip"


def test_page_check_matches_variant_in_multiple_offers_and_skips_ambiguous(shop):
    url = "https://shop.example/products/mug"
    matched_html = _ld_json_page({"@graph": [{"@type": "Product", "offers": [
        {"@type": "Offer", "sku": "SKU-OTHER", "price": "99.00", "priceCurrency": "USD"},
        {"@type": "Offer", "sku": "SKU-A", "price": "20.00", "priceCurrency": "USD"},
    ]}]})
    shop([[_variant("a", 2000, "USD", sku="SKU-A")]], {"a": (2000, "USD")},
         product_urls={0: url}, pages={url: matched_html})
    assert next(c for c in sc.check("shop.example")["checks"] if c["name"] == "page")["status"] == "ok"

    ambiguous_html = _ld_json_page({"@type": "Product", "offers": [
        {"@type": "Offer", "sku": "SKU-1", "price": "20.00", "priceCurrency": "USD"},
        {"@type": "Offer", "sku": "SKU-2", "price": "25.00", "priceCurrency": "USD"},
    ]})
    shop([[_variant("a", 2000, "USD", sku="SKU-MISSING")]], {"a": (2000, "USD")},
         product_urls={0: url}, pages={url: ambiguous_html})
    assert next(c for c in sc.check("shop.example")["checks"] if c["name"] == "page")["status"] == "skip"

    empty_sku_html = _ld_json_page({"@type": "Product", "offers": [
        {"@type": "Offer", "sku": "", "price": "20.00", "priceCurrency": "USD"},
        {"@type": "Offer", "sku": "SKU-2", "price": "25.00", "priceCurrency": "USD"},
    ]})
    shop([[_variant("a", 2000, "USD", sku="")]], {"a": (2000, "USD")},
         product_urls={0: url}, pages={url: empty_sku_html})
    assert next(c for c in sc.check("shop.example")["checks"] if c["name"] == "page")["status"] == "skip"


def test_fetch_page_blocks_redirects_oversize_and_private_hosts(monkeypatch):
    def redirect(self, request, timeout):
        raise sc.HTTPError(request.full_url, 302, "Found", {"Location": "https://evil.example/"}, None)

    monkeypatch.setattr("urllib.request.OpenerDirector.open", redirect)
    with pytest.raises(sc.CannotCheck, match="redirect"):
        sc._fetch_page("https://shop.example/p", "shop.example")

    class _Huge:
        headers = type("H", (), {"get_content_charset": lambda self: "utf-8"})()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, limit):
            return b"a" * limit

    monkeypatch.setattr("urllib.request.OpenerDirector.open", lambda self, req, timeout: _Huge())
    with pytest.raises(sc.CannotCheck, match="too large"):
        sc._fetch_page("https://shop.example/p", "shop.example")

    _resolves_to(monkeypatch, shop="10.0.0.5")
    with pytest.raises(sc.CannotCheck, match="not a public store address"):
        sc._fetch_page("https://shop.example/p", "shop.example", public=True)


@pytest.mark.parametrize("offer", [
    {"@type": "Offer", "url": "https://shop.example/p?variant=111", "price": "20.00", "priceCurrency": "USD"},
    {"@type": "Offer", "sku": "SMALL", "price": "20.00", "priceCurrency": "USD"},
])
def test_page_check_skips_single_offer_for_different_variant(shop, offer):
    url = "https://shop.example/products/mug"
    html = _ld_json_page({"@type": "Product", "offers": offer})
    shop([[_variant("222", 2500, "USD", sku="LARGE")]], {"222": (2500, "USD")},
         product_urls={0: url}, pages={url: html})
    result = sc.check("shop.example")
    assert result["ok"]
    assert next(c for c in result["checks"] if c["name"] == "page")["status"] == "skip"


def test_page_check_skips_unnamed_single_offer_when_product_has_multiple_variants(shop):
    url = "https://shop.example/products/mug"
    html = _ld_json_page({"@type": "Product",
                          "offers": {"@type": "Offer", "price": "20.00", "priceCurrency": "USD"}})
    shop([[_variant("a", 2500, "USD"), _variant("b", 3000, "USD")]], {"a": (2500, "USD")},
         product_urls={0: url}, pages={url: html})
    result = sc.check("shop.example")
    assert result["ok"]
    assert next(c for c in result["checks"] if c["name"] == "page")["status"] == "skip"


def test_page_check_skips_malformed_urls_and_html_without_crashing(shop, monkeypatch):
    # Invalid IPv6 page URL -> skip, never fetched
    store = shop([[_variant("a")]], {"a": (2000, "USD")}, product_urls={0: "https://[bad"})
    result = sc.check("shop.example")
    assert result["ok"]
    assert next(c for c in result["checks"] if c["name"] == "page")["status"] == "skip"
    assert store.page_calls == []

    # Invalid IPv6 offer URL inside JSON-LD -> skip
    url = "https://shop.example/products/mug"
    bad_offer_html = _ld_json_page({"@type": "Product",
                                    "offers": {"@type": "Offer", "url": "https://[bad",
                                               "price": "20.00", "priceCurrency": "USD"}})
    shop([[_variant("a")]], {"a": (2000, "USD")}, product_urls={0: url}, pages={url: bad_offer_html})
    result = sc.check("shop.example")
    assert result["ok"]
    assert next(c for c in result["checks"] if c["name"] == "page")["status"] == "skip"

    # Malformed HTML containing <![foo bar]> -> skip
    shop([[_variant("a")]], {"a": (2000, "USD")},
         product_urls={0: url}, pages={url: "<html><body><![foo bar]></body></html>"})
    result = sc.check("shop.example")
    assert result["ok"]
    assert next(c for c in result["checks"] if c["name"] == "page")["status"] == "skip"


def test_fetch_page_turns_non_ascii_url_and_bad_charset_into_cannot_check(monkeypatch):
    # Non-ASCII URL path -> UnicodeEncodeError turned into CannotCheck (skip)
    def raise_unicode(self, request, timeout):
        raise UnicodeEncodeError("ascii", "/é", 1, 2, "ordinal not in range(128)")

    monkeypatch.setattr("urllib.request.OpenerDirector.open", raise_unicode)
    with pytest.raises(sc.CannotCheck, match="no answer from"):
        sc._fetch_page("https://shop.example/é", "shop.example")

    # Invalid Content-Type charset -> LookupError turned into CannotCheck (skip)
    class _BadCharset:
        headers = type("H", (), {"get_content_charset": lambda self: "nonsense"})()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, _limit):
            return b"<html></html>"

    monkeypatch.setattr("urllib.request.OpenerDirector.open", lambda self, req, timeout: _BadCharset())
    with pytest.raises(sc.CannotCheck, match="unknown charset"):
        sc._fetch_page("https://shop.example/p", "shop.example")


def test_cli_check_json_includes_failed_country_among_two(monkeypatch, capsys):
    from mcp_server.cli import main

    def fake_check(store, country, query=None, browser=False):
        if country == "GB":
            raise sc.CannotCheck("store returned 403")
        return {"store": store, "country": country, "ok": True}

    monkeypatch.setattr(sc, "check", fake_check)
    rc = main(["check", "shop.example", "--country", "US", "--country", "GB", "--json"])
    assert rc == 2
    out = json.loads(capsys.readouterr().out)
    assert out == [
        {"store": "shop.example", "country": "US", "ok": True},
        {"store": "shop.example", "country": "GB", "ok": False, "error": "store returned 403"},
    ]


def test_cli_check_json_includes_single_failed_country(monkeypatch, capsys):
    from mcp_server.cli import main

    def fake_check(store, country, query=None, browser=False):
        raise sc.CannotCheck("store returned 403")

    monkeypatch.setattr(sc, "check", fake_check)
    rc = main(["check", "shop.example", "--country", "GB", "--json"])
    assert rc == 2
    out = json.loads(capsys.readouterr().out)
    assert out == {
        "store": "shop.example",
        "country": "GB",
        "ok": False,
        "error": "store returned 403",
    }
