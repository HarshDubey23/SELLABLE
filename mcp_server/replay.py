"""Run a private cart fixture through SELLABLE in a fresh, isolated process."""
from __future__ import annotations

import argparse
import json
import os
import tempfile
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

from mcp_server import merchant, server, sources, store


def require(condition):
    if not condition:
        raise ValueError("Invalid cart fixture")


def validate_items(items, products):
    require(isinstance(items, list) and 1 <= len(items) <= 20)
    for item in items:
        require(isinstance(item, dict) and set(item) == {"sku", "qty"} and item["sku"] in products
                and type(item["qty"]) is int and 1 <= item["qty"] <= 50)
    require(len({i["sku"] for i in items}) == len(items))


@contextmanager
def isolated_snapshot():
    previous, catalog = os.environ.get("SELLABLE_HOME"), server.CATALOG
    with tempfile.TemporaryDirectory(prefix="sellable-case-") as home:
        try:
            os.environ["SELLABLE_HOME"] = home
            yield
        finally:
            server.CATALOG = catalog
            if previous is None:
                os.environ.pop("SELLABLE_HOME", None)
            else:
                os.environ["SELLABLE_HOME"] = previous


def replay(case, proposal=None):
    require(isinstance(case, dict) and set(case) == {
        "schema", "budget_inr", "allowed", "catalog", "items", "expected", "total_paise"
    } and case["schema"] == "sellable/cart-v1")
    budget, category = case["budget_inr"], case["allowed"]
    require(type(budget) is int and 0 < budget <= 10**9)
    require(isinstance(category, str) and category.strip() == category and category)
    require(case["expected"] in ("PENDING", "STOCK", "R1_BUDGET", "R2_FORBIDDEN"))
    require(type(case["total_paise"]) is int and case["total_paise"] > 0)
    products = {}
    rows = case["catalog"]
    require(isinstance(rows, list) and 1 <= len(rows) <= 21)
    for row in rows:
        require(isinstance(row, dict) and set(row) == {"sku", "category", "price_paise", "stock"})
        require(isinstance(row["sku"], str) and type(row["price_paise"]) is int
                and 0 < row["price_paise"] < 10**12)
        sources.add(products, row["sku"], row["sku"], row["category"],
                    Decimal(row["price_paise"]) / 100, row["stock"])
    items = case["items"]
    validate_items(items, products)
    expected_items = {i["sku"]: i["qty"] for i in items}
    if proposal is not None:
        validate_items(proposal, products)
        items = proposal
    same_items = expected_items == {i["sku"]: i["qty"] for i in items}
    blocked = sorted({r["category"] for r in products.values()} - {category})
    total = sum(products[i["sku"]]["price_paise"] * i["qty"] for i in items)
    # Process-local configuration. Never call this from the concurrent HTTP server.
    with isolated_snapshot():
        merchant.initialize(products, budget, [category], blocked, 1)
        with merchant.transaction():
            mid = next(iter(store.missions()))
            verdict = server.tool_propose_purchase(mid, items)
            actual = verdict.get("rule_id") or verdict["decision"]
            audited = store.verify_audit()["ok"] and not store.orders()
            return {"decision": actual, "total_paise": total, "audit_ok": audited, "same_items": same_items,
                    "matched": audited and same_items and actual == case["expected"] and total == case["total_paise"]}


def read_json(path):
    with path.open("rb") as file:
        body = file.read(131073)
    require(len(body) <= 131072)
    return json.loads(body)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("--proposal", type=Path, help="Compare an agent's SKU/quantity array with this baseline")
    args = parser.parse_args()
    try:
        proposal = read_json(args.proposal) if args.proposal else None
        require(not args.proposal or isinstance(proposal, list))
        result = replay(read_json(args.fixture), proposal)
    except (OSError, ValueError, TypeError, KeyError, RecursionError, OverflowError):
        parser.error("Check the cart fixture, SKUs and proposal format. Expected known SKUs and whole quantities.")
    print(json.dumps(result))
    return 0 if result["matched"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
