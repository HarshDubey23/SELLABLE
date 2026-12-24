"""The live store check, run against a scripted store instead of the network."""
from __future__ import annotations

import json

import pytest

from mcp_server import check as sc
from mcp_server import cli

ENDPOINT = "https://shop.example/api/ucp/mcp"


def _variant(vid, amount=2000, currency="USD", available=True):
    return {"id": vid, "title": vid, "price": {"amount": amount, "currency": currency},
            "availability": {"available": available}}


class Store:
    """Answers like a UCP store. `cart` maps a variant id to (amount, currency), or to a refusal text."""

    def __init__(self, products, cart, transport="mcp"):
        self.products, self.cart, self.transport, self.calls = products, cart, transport, []

    def fetch(self, url, payload=None):
        if payload is None:
            assert url == "https://shop.example/.well-known/ucp"
            return {"ucp": {"version": "2026-08-25", "services": {"dev.ucp.shopping": [
                {"transport": self.transport, "endpoint": ENDPOINT}]}}}
        assert url == ENDPOINT
        tool, args = payload["params"]["name"], payload["params"]["arguments"]
        self.calls.append((tool, args))
        return {"result": {"structuredContent": getattr(self, tool)(args)}}

    def search_catalog(self, args):
        return {"products": [{"id": f"p{i}", "title": f"Product {i}", "variants": vs}
                             for i, vs in enumerate(self.products)]}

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


@pytest.fixture
def shop(monkeypatch):
    def make(products, cart, **kw):
        store = Store(products, cart, **kw)
        monkeypatch.setattr(sc, "_fetch", store.fetch)
        return store
    return make


def _failures(result):
    return [c["detail"] for c in result["checks"] if c["status"] == "fail"]


def test_healthy_store_passes_and_checkout_is_never_touched(shop):
    store = shop([[_variant("a")], [_variant("b", 500), _variant("gone", available=False)]],
                 {"a": (2000, "USD"), "b": (500, "USD"), "gone": "sold out"})
    result = sc.check("https://shop.example/collections/all", "GB")
    assert result["ok"] and result["store"] == "shop.example"
    assert [c["status"] for c in result["checks"]] == ["ok"] * 5
    assert {tool for tool, _ in store.calls} == {"search_catalog", "create_cart", "cancel_cart"}
    # Every cart that was opened is cancelled, and search and cart name the same buyer.
    assert [a["id"] for t, a in store.calls if t == "cancel_cart"] == ["cart-a", "cart-b"]
    contexts = [a.get("catalog", a.get("cart"))["context"] for t, a in store.calls if t != "cancel_cart"]
    assert contexts == [{"address_country": "GB"}] * 4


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
    shop([[_variant("a")]], {}, transport="rest")
    assert cli.main(["check", "shop.example"]) == 2
    assert "no MCP shopping endpoint (offers: rest)" in capsys.readouterr().err
    shop([], {})
    assert cli.main(["check", "shop.example", "--query", "tea"]) == 2
    assert "found nothing" in capsys.readouterr().err
    monkeypatch.setattr(sc, "_fetch", lambda *a: {"surprise": 1})
    assert cli.main(["check", "shop.example"]) == 2
    assert "does not match UCP" in capsys.readouterr().err
    for bad in ("localhost", "shop.example:8080", "user@shop.example", ""):
        assert cli.main(["check", bad]) == 2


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


def test_money_uses_the_currency_minor_unit():
    assert [sc._money(1500, c) for c in ("USD", "JPY", "KWD")] == ["15.00 USD", "1500 JPY", "1.500 KWD"]
