"""Tests for `sellable-merchant check` and error-collecting catalog validation."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from mcp_server import sources


def test_merchant_check_clean_csv_exits_0_and_writes_nothing(tmp_path: Path):
    csv_path = tmp_path / "shop.csv"
    csv_path.write_text(
        "sku,name,category,price_inr,stock\n"
        "SKU-1,Bat,cricket,899,5\n"
        "SKU-2,Ball,cricket,199,10\n",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [sys.executable, "-m", "mcp_server.merchant", "check", "csv", str(csv_path)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0
    assert "2 usable products; categories: cricket" in proc.stdout
    assert set(tmp_path.iterdir()) <= {csv_path, tmp_path / "test.db"}


def test_merchant_check_broken_csv_reports_all_three_bad_rows(tmp_path: Path):
    csv_path = tmp_path / "broken.csv"
    csv_path.write_text(
        "sku,name,category,price_inr,stock\n"
        "SKU-1,Bat,cricket,899,5\n"
        ",NoSku,cricket,100,1\n"
        "SKU-2,BadPrice,cricket,-50,1\n"
        "SKU-3,BadStock,cricket,100,abc\n",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [sys.executable, "-m", "mcp_server.merchant", "check", "csv", str(csv_path)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 1
    assert "row 3" in proc.stderr
    assert "row 4" in proc.stderr
    assert "row 5" in proc.stderr
    assert "1 usable products; categories: cricket" in proc.stdout


def test_sources_shopify_and_woo_collect_multiple_errors():
    def fake_shopify(_url, _headers, _body=None):
        return (
            {
                "data": {
                    "shop": {"currencyCode": "INR", "plan": {"partnerDevelopment": True}},
                    "productVariants": {
                        "nodes": [
                            {
                                "sku": "OK-1",
                                "displayName": "Good",
                                "price": "100",
                                "inventoryQuantity": 2,
                                "inventoryItem": {"tracked": True},
                                "product": {"status": "ACTIVE", "productType": "gear"},
                            },
                            {
                                "sku": "BAD-1",
                                "displayName": "Untracked",
                                "price": "100",
                                "inventoryQuantity": 2,
                                "inventoryItem": {"tracked": False},
                                "product": {"status": "ACTIVE", "productType": "gear"},
                            },
                            {
                                "sku": "",
                                "displayName": "NoSku",
                                "price": "100",
                                "inventoryQuantity": 2,
                                "inventoryItem": {"tracked": True},
                                "product": {"status": "ACTIVE", "productType": "gear"},
                            },
                        ],
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                    },
                }
            },
            {},
        )

    s_errors: list[str] = []
    s_products = sources.shopify("example.myshopify.com", token="tok", fetch=fake_shopify, errors=s_errors)
    assert "OK-1" in s_products
    assert len(s_errors) == 2

    def fake_woo(url, _headers):
        if "woocommerce_currency" in url:
            return {"value": "INR"}, {}
        return (
            [
                {
                    "id": 1,
                    "sku": "W-1",
                    "name": "Good",
                    "type": "simple",
                    "manage_stock": True,
                    "categories": [{"slug": "gear"}],
                    "price": "150",
                    "stock_quantity": 3,
                    "stock_status": "instock",
                },
                {
                    "id": 2,
                    "sku": "W-2",
                    "name": "Var",
                    "type": "variable",
                    "manage_stock": True,
                    "categories": [{"slug": "gear"}],
                    "price": "150",
                    "stock_quantity": 3,
                    "stock_status": "instock",
                },
            ],
            {"X-WP-TotalPages": "1"},
        )

    w_errors: list[str] = []
    w_products = sources.woo("https://shop.example.com", "k", "s", fetch=fake_woo, errors=w_errors)
    assert "W-1" in w_products
    assert len(w_errors) == 1


def test_start_load_still_refuses_csv_with_one_bad_row(tmp_path: Path):
    import pytest

    csv_path = tmp_path / "one_bad.csv"
    csv_path.write_text(
        "sku,name,category,price_inr,stock\n"
        "SKU-1,Bat,cricket,-10,5\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="row 2: price_inr: expected positive INR with at most two decimals"):
        sources.load("csv", str(csv_path))
