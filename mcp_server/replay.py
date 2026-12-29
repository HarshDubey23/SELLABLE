"""Replay a cart fixture or folder with isolated temporary storage per case."""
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


class InputError(ValueError):
    """A diagnostic safe to print without exposing cart contents."""


def read_json(path):
    try:
        with path.open("rb") as file:
            body = file.read(131073)
    except OSError as exc:
        raise InputError(f"cannot read {path.name!r}: {exc.strerror}") from exc
    if len(body) > 131072:
        raise InputError(f"{path.name!r} exceeds 128 KiB")
    try:
        return json.loads(body)
    except json.JSONDecodeError as exc:
        raise InputError(f"invalid JSON in {path.name!r} at line {exc.lineno}, column {exc.colno}") from exc
    except (ValueError, RecursionError) as exc:
        raise InputError(f"invalid JSON in {path.name!r}") from exc


def run_case(path, proposal=None):
    case = read_json(path)
    try:
        return replay(case, proposal)
    except (ValueError, TypeError, KeyError, RecursionError, OverflowError) as exc:
        raise InputError("invalid cart fixture or items: check schema, SKUs and quantities") from exc
    except OSError as exc:
        raise InputError("cannot access temporary replay storage") from exc


def run_folder(folder):
    try:
        cases = sorted(p for p in folder.iterdir() if p.suffix.lower() == ".json" and p.is_file())
    except OSError as exc:
        raise InputError(f"cannot list fixtures: {exc.strerror}") from exc
    if not cases:
        raise InputError("no .json fixtures in directory")
    matched = 0
    for path in cases:
        try:
            result = run_case(path)
        except InputError as exc:
            result = {"matched": False, "error": str(exc)}
        matched += int(result["matched"])
        print(json.dumps({"file": path.name, **result}))
    failed = len(cases) - matched
    print(json.dumps({"summary": {"matched": matched, "failed": failed}}))
    return int(failed > 0)


def main():
    parser = argparse.ArgumentParser(prog="sellable-replay", description=__doc__)
    parser.add_argument("fixture", type=Path, help="A cart-v1 file or directory of .json fixtures")
    parser.add_argument("--proposal", type=Path, help="Compare an agent's SKU/quantity array with this baseline")
    parser.add_argument("--version", action="version", help="print the installed version and exit",
                        version=f"%(prog)s {server.SERVER_INFO['version']}")
    args = parser.parse_args()
    try:
        if args.fixture.is_dir():
            if args.proposal:
                parser.error("--proposal requires a single fixture file")
            return run_folder(args.fixture)
        proposal = read_json(args.proposal) if args.proposal else None
        if args.proposal and not isinstance(proposal, list):
            parser.error("invalid proposal: expected a JSON array of SKU and quantity objects")
        result = run_case(args.fixture, proposal)
    except InputError as exc:
        parser.error(str(exc))
    except OSError as exc:
        parser.error(f"cannot access fixture: {exc.strerror}")
    print(json.dumps(result))
    return 0 if result["matched"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
