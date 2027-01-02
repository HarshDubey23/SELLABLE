"""Tests for multi-currency display formatting, Shopify/Woo imports, and CLI --currency (#143 Part 2)."""
from __future__ import annotations

import json

import pytest

from apps.api.gateway.currency import format_money
from mcp_server import cli, server, sources, store


def test_format_money_symbols_exponents_and_grouping():
    assert format_money(12999900) == "₹1,29,999.00"
    assert format_money(12999900, "INR") == "₹1,29,999.00"
    assert format_money(1999, "USD") == "$19.99"
    assert format_money(123450, "EUR") == "€1,234.50"
    assert format_money(2500, "GBP") == "£25.00"
    assert format_money(1500, "JPY") == "¥1,500"
    assert format_money(12500, "KWD") == "KWD 12.500"
    assert format_money(-500, "USD") == "$-5.00"
    with pytest.raises(ValueError, match="Unsupported or unknown currency"):
        format_money(100, "ZZZ")


def _shopify_payload(currency_code: str, *, dev: bool = True, price: str = "19.99"):
    return (
        {
            "data": {
                "shop": {
                    "currencyCode": currency_code,
                    "plan": {"partnerDevelopment": dev},
                },
                "productVariants": {
                    "pageInfo": {"hasNextPage": False, "endCursor": None},
                    "nodes": [
                        {
                            "sku": "USD-BOOK-1",
                            "displayName": "Distributed Systems Handbook",
                            "price": price,
                            "inventoryQuantity": 7,
                            "inventoryItem": {"tracked": True},
                            "product": {"status": "ACTIVE", "productType": "books"},
                        }
                    ],
                },
            }
        },
        {},
    )


def test_shopify_usd_development_store_import_succeeds():
    products = sources.shopify(
        "demo-usd.myshopify.com",
        token="tok-dev",
        fetch=lambda url, headers, data=None: _shopify_payload("USD", dev=True, price="19.99"),
    )
    assert "USD-BOOK-1" in products
    item = products["USD-BOOK-1"]
    assert item["price_paise"] == 1999
    assert item["currency"] == "USD"
    assert item["stock"] == 7


def test_shopify_jpy_zero_decimal_import_and_guards():
    products = sources.shopify(
        "demo-jpy.myshopify.com",
        token="tok-dev",
        fetch=lambda url, headers, data=None: _shopify_payload("JPY", dev=True, price="1500"),
    )
    assert products["USD-BOOK-1"]["price_paise"] == 1500
    assert products["USD-BOOK-1"]["currency"] == "JPY"

    # Non-development store stays refused even with valid USD currency.
    with pytest.raises(ValueError, match="Requires a Shopify development store"):
        sources.shopify(
            "prod-usd.myshopify.com",
            token="tok-prod",
            fetch=lambda url, headers, data=None: _shopify_payload("USD", dev=False),
        )

    # Unknown currency fails closed.
    with pytest.raises(ValueError, match="Unsupported Shopify store currency"):
        sources.shopify(
            "bad-ccy.myshopify.com",
            token="tok-dev",
            fetch=lambda url, headers, data=None: _shopify_payload("XXX", dev=True),
        )


def test_woo_eur_and_jpy_imports_and_unknown_currency_refusal():
    def make_fetch(currency: str, price: str):
        def _fetch(url, headers):
            if url.endswith("woocommerce_currency"):
                return {"value": currency}, {}
            return (
                [
                    {
                        "id": 10,
                        "sku": "WOO-1",
                        "name": "Notebook",
                        "type": "simple",
                        "manage_stock": True,
                        "stock_status": "instock",
                        "stock_quantity": 4,
                        "price": price,
                        "categories": [{"slug": "stationery"}],
                    }
                ],
                {"X-WP-TotalPages": "1"},
            )

        return _fetch

    eur_products = sources.woo("https://shop.example.com", "ck_1", "cs_1", fetch=make_fetch("EUR", "12.50"))
    assert eur_products["WOO-1"]["price_paise"] == 1250
    assert eur_products["WOO-1"]["currency"] == "EUR"

    jpy_products = sources.woo("https://shop.example.com", "ck_1", "cs_1", fetch=make_fetch("JPY", "980"))
    assert jpy_products["WOO-1"]["price_paise"] == 980
    assert jpy_products["WOO-1"]["currency"] == "JPY"

    with pytest.raises(ValueError, match="Unsupported WooCommerce store currency"):
        sources.woo("https://shop.example.com", "ck_1", "cs_1", fetch=make_fetch("ZZZ", "10.00"))


def test_cli_mission_new_with_currency_and_mcp_display_and_r14(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))

    # Create a USD mission via CLI --currency USD
    rc = cli.main(["mission", "new", "--budget", "50", "--category", "books", "--currency", "USD"])
    assert rc == 0
    created = json.loads(capsys.readouterr().out)
    assert created["currency"] == "USD"
    assert created["budget_paise"] == 5000
    assert "$50" in created["intent"]

    # Create a JPY mission via CLI --currency JPY (0 decimals -> 5000 minor units)
    rc_jpy = cli.main(["mission", "new", "--budget", "5000", "--category", "books", "--currency", "JPY"])
    assert rc_jpy == 0
    created_jpy = json.loads(capsys.readouterr().out)
    assert created_jpy["currency"] == "JPY"
    assert created_jpy["budget_paise"] == 5000
    assert "¥5,000" in created_jpy["intent"]

    # Fractional JPY and lowercase currency are refused by CLI
    with pytest.raises(SystemExit):
        cli.main(["mission", "new", "--budget", "50.5", "--category", "books", "--currency", "JPY"])
    with pytest.raises(SystemExit):
        cli.main(["mission", "new", "--budget", "50", "--category", "books", "--currency", "usd"])

    # MCP server formats USD mission, product, proposal, and order with $ and enforces R14 on mixed basket
    usd_sku = "TEST-USD-MCP-1"
    monkeypatch.setitem(
        server.CATALOG,
        usd_sku,
        {
            "sku": usd_sku,
            "name": "USD Book",
            "category": "books",
            "price_paise": 1999,
            "floor_paise": 1000,
            "ceiling_paise": 5000,
            "currency": "USD",
            "stock": 5,
        },
    )

    with store.locked():
        missions_out = server.tool_list_missions()["missions"]
        view = next(m for m in missions_out if m["mission_id"] == created["mission_id"])
        assert view["currency"] == "USD"
        assert view["budget"] == "$50.00"

        # Matching USD basket approves and formats in USD
        prop = server.tool_propose_purchase(
            created["mission_id"],
            [{"sku": usd_sku, "qty": 1}],
            justification="Buy USD book",
        )
        assert prop["decision"] == "APPROVE", prop
        assert prop["total"] == "$19.99"
        assert prop["lines"][0]["unit"] == "$19.99"

        order = server.tool_place_order(prop["approval_id"])
        assert order["status"] == "PAID"
        assert order["amount"] == "$19.99"
        assert order["currency"] == "USD"

        # Mixed INR catalog item in USD mission is refused with R14_CURRENCY
        inr_sku = next(
            s for s, p in server.CATALOG.items() if p.get("currency") is None and p["category"] == "books"
        )
        mixed = server.tool_propose_purchase(
            created["mission_id"],
            [{"sku": inr_sku, "qty": 1}],
            justification="Mixed currency test",
        )
        assert mixed["decision"] == "REJECT"
        assert mixed["rule_id"] == "R14_CURRENCY"


def _signed_amount(tmp_path, monkeypatch, currency=None):
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    rec = store.new_mission(intent="books", budget_paise=2000, allowed=["books"],
                            forbidden=[], hours=24, currency=currency)
    rows = cli._audit_rows(store.audit_entries(), 0, None)
    signed = [r for r in rows if r["type"] == "MISSION_SIGNED"]
    return rec, signed[-1]["amount"]


def test_audit_log_shows_a_dollar_mission_in_dollars(tmp_path, monkeypatch):
    rec, amount = _signed_amount(tmp_path, monkeypatch, "USD")
    assert rec["currency"] == "USD"
    assert amount == "$20.00"


def test_audit_log_keeps_a_rupee_mission_in_rupees(tmp_path, monkeypatch):
    _, amount = _signed_amount(tmp_path, monkeypatch, None)
    assert amount == "₹20.00"


def test_audit_log_uses_the_mission_currency_for_events_that_omit_it(tmp_path, monkeypatch):
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    rec = store.new_mission(intent="books", budget_paise=2000, allowed=["books"],
                            forbidden=[], hours=24, currency="USD")
    entries = [{"body": {"type": "ORDER", "mission_id": rec["mission_id"],
                         "order_id": "o_1", "amount_paise": 2000, "ts": 0}}]
    rows = cli._audit_rows(entries, 0, None)
    assert rows[0]["amount"] == "$20.00"
