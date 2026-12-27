"""Storefront checks never need a network or merchant credentials."""
import pytest

from mcp_server import storefront as shop


def product():
    return {
        "id": shop.PREFIX + "123", "title": "Blue", "availableForSale": True,
        "price": {"amount": "249.99", "currencyCode": "INR"},
        "product": {"title": "Watch", "handle": "watch", "requiresSellingPlan": False},
    }


def test_server_reprices_each_lookup(monkeypatch):
    row = product()

    def fetch(store, query, variables):
        assert store == "boat"
        if query == shop.SEARCH:
            return {"products": {"nodes": [{"variants": {"nodes": [row]}}]}}
        assert variables == {"ids": [shop.PREFIX + "123"]}
        return {"nodes": [row]}

    monkeypatch.setattr(shop, "fetch", fetch)
    assert shop.lookup({"store": "boat", "term": "watch"})["products"][0][0]["paise"] == 24999
    basket = {"store": "boat", "items": [{"sku": "123", "qty": 2}]}
    row["price"]["amount"] = "250.50"
    assert shop.lookup(basket)["subtotal"] == 50100
    row["availableForSale"] = False
    with pytest.raises(ValueError):
        shop.lookup(basket)


@pytest.mark.parametrize("payload", [
    {"store": "other", "term": "watch"},
    {"store": "boat", "items": [{"sku": "123", "qty": 1, "price": 1}]},
    {"store": "boat", "items": [{"sku": "123", "qty": True}]},
    {"store": "boat", "items": [{"sku": "123", "qty": 1}] * 2},
    {"store": "boat", "items": [{"sku": "123:2", "qty": 1}]},
    {"thumbnail": "https://cdn.shopify.com.example.org/fake.jpg"},
    {"thumbnail": "https://cdn.shopify.com/s/files/1/0057/8938/4802/files/a_360x.svg"},
])
def test_reject_invalid_input(payload, monkeypatch):
    monkeypatch.setattr(shop, "fetch", lambda *_: pytest.fail("unexpected network call"))
    with pytest.raises(ValueError):
        shop.lookup(payload)


def test_only_known_available_inr_goods():
    assert shop.variant(None) is None
    v = product()
    v["price"]["currencyCode"] = "USD"
    assert shop.variant(v) is None
    v = product()
    v["product"]["requiresSellingPlan"] = True
    assert shop.variant(v) is None
