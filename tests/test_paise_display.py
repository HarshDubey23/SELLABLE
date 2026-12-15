"""Verify that API and checkout amount displays preserve paise."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from apps.api.main import app
from apps.api.market.explain import explain_winner
from apps.api.market.score import OfferFacts, ScoredOffer
from apps.api.tools import orders


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def test_checkout_page_shows_paise_for_negotiated_amount(client: TestClient, monkeypatch):
    order_id = "ord_test_negotiated_paise"
    monkeypatch.setitem(orders, order_id, {
        "order_id": order_id,
        "amount_paise": 137908,
        "currency": "INR",
        "status": "created",
    })
    monkeypatch.delenv("RAZORPAY_KEY_ID", raising=False)

    res = client.get(f"/checkout/{order_id}")
    assert res.status_code == 200
    assert "Rs 1,379.08" in res.text


def test_checkout_page_with_razorpay_key_does_not_round_paise(client: TestClient, monkeypatch):
    order_id = "ord_test_negotiated_rounding"
    monkeypatch.setitem(orders, order_id, {
        "order_id": order_id,
        "amount_paise": 137950,
        "currency": "INR",
        "status": "created",
    })
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_test_dummy")

    res = client.get(f"/checkout/{order_id}")
    assert res.status_code == 200
    assert "Rs 1,379.50" in res.text
    assert "Rs 1,380" not in res.text


def test_catalog_and_product_displays_include_two_decimals(client: TestClient):
    prod = client.get("/tools/get_product/BAT-001")
    assert prod.status_code == 200
    assert prod.json()["price_display"] == "Rs 1,499.00"

    search = client.get("/tools/search_products?query=SG%20Cricket%20Bat")
    assert search.status_code == 200
    bat = next(r for r in search.json()["results"] if r["sku"] == "BAT-001")
    assert bat["price_display"] == "Rs 1,499.00"

    cat = client.get("/catalog")
    assert cat.status_code == 200
    cat_bat = next(r for r in cat.json()["items"] if r["sku"] == "BAT-001")
    assert cat_bat["price_display"] == "Rs 1,499.00"


def test_explain_winner_preserves_paise_difference():
    winner = ScoredOffer(
        merchant_id="M1",
        offer_id="o1",
        score=800,
        components={"price": 800},
        contributions={"price": 400},
    )
    runner = ScoredOffer(
        merchant_id="M2",
        offer_id="o2",
        score=700,
        components={"price": 700},
        contributions={"price": 300},
    )
    facts = {
        "M1": OfferFacts(merchant_id="M1", offer_id="o1", total_paise=137908,
                         delivery_days=2, warranty_years=1, line_count=1),
        "M2": OfferFacts(merchant_id="M2", offer_id="o2", total_paise=137000,
                         delivery_days=3, warranty_years=1, line_count=1),
    }
    explanation = explain_winner(
        winner=winner,
        ranked=[winner, runner],
        facts=facts,
        weights={"price": 45, "delivery": 25, "warranty": 15, "completeness": 15},
    )
    price_reason = next(r for r in explanation["reasons"] if r["dimension"] == "price")
    assert "Rs 9.08" in price_reason["text"]
