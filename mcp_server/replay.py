"""Replay a cart fixture or folder with isolated temporary storage per case."""
from __future__ import annotations

import argparse
import json
import re
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from mcp_server import merchant, server, sources, store


def require(condition: object, message: str) -> None:
    if not condition:
        raise InputError(f"invalid cart fixture: {message}")


def require_fields(value: Any, fields: set[str], label: str) -> None:
    require(isinstance(value, dict), f"{label}: expected an object")
    missing = fields - value.keys()
    require(not missing, f"{label}: missing field: {', '.join(sorted(missing))}")
    require(not (value.keys() - fields), f"{label}: unexpected field")


def validate_items(items: Any, products: Any, label: str="items") -> Any:
    require(isinstance(items, list) and 1 <= len(items) <= 20,
            f"{label} must contain 1 to 20 entries")
    seen = set()
    normalized = []
    for index, item in enumerate(items, 1):
        row = f"{label}, row {index}"
        require_fields(item, {"sku", "qty"}, row)
        sku = item["sku"]
        require(isinstance(sku, str), f"{row}: sku must be a string")
        sku = sku.strip().upper()
        require(sku in products, f"{row}: sku must exist in catalog")
        require(type(item["qty"]) is int and 1 <= item["qty"] <= 50,
                f"{row}: qty must be from 1 to 50")
        require(sku not in seen, f"{row}: sku must be unique")
        seen.add(sku)
        normalized.append({"sku": sku, "qty": item["qty"]})
    return normalized


@contextmanager
def isolated_snapshot(products: Any) -> Iterator[None]:
    with tempfile.TemporaryDirectory(prefix="sellable-case-") as home, store.use_home(home):
        token = server.catalog_override.set(products)
        try:
            yield
        finally:
            server.catalog_override.reset(token)


def replay(case: Any, proposal: Any=None, explain: bool=False) -> dict[str, Any]:
    require_fields(case, {
        "schema", "budget_inr", "allowed", "catalog", "items", "expected", "total_paise"
    }, "fixture")
    require(case["schema"] == "sellable/cart-v1", "schema must be sellable/cart-v1")
    budget, category = case["budget_inr"], case["allowed"]
    require(type(budget) is int and 0 < budget <= 10**9,
            "budget_inr must be a whole number from 1 to 1000000000")
    require(isinstance(category, str) and category.strip() == category and category,
            "allowed must be a nonempty category without surrounding whitespace")
    require(case["expected"] in ("PENDING", "STOCK", "R1_BUDGET", "R2_FORBIDDEN"),
            "expected must be PENDING, STOCK, R1_BUDGET or R2_FORBIDDEN")
    require(type(case["total_paise"]) is int and case["total_paise"] > 0,
            "total_paise must be a positive whole number")
    products: dict[str, Any] = {}
    rows = case["catalog"]
    require(isinstance(rows, list) and 1 <= len(rows) <= 21,
            "catalog must contain 1 to 21 entries")
    for index, row in enumerate(rows, 1):
        label = f"catalog, row {index}"
        require_fields(row, {"sku", "category", "price_paise", "stock"}, label)
        require(isinstance(row["sku"], str), f"{label}: sku must be a string")
        sku = row["sku"].strip().upper()
        require(re.fullmatch(r"[A-Z0-9][A-Z0-9_.-]{0,79}", sku), f"{label}: invalid sku")
        require(sku not in products, f"{label}: duplicate sku")
        require(type(row["price_paise"]) is int and 0 < row["price_paise"] < 10**12,
                f"{label}: price_paise must be a positive whole number below 1000000000000")
        require(type(row["stock"]) is int and row["stock"] >= 0,
                f"{label}: stock must be a nonnegative whole number")
        require(isinstance(row["category"], str) and row["category"].strip(),
                f"{label}: category must be a nonempty string")
        sources.add(products, row["sku"], row["sku"], row["category"],
                    Decimal(row["price_paise"]) / 100, row["stock"])
    items = validate_items(case["items"], products)
    expected_items = {i["sku"]: i["qty"] for i in items}
    if proposal is not None:
        items = validate_items(proposal, products, "proposal")
    same_items = expected_items == {i["sku"]: i["qty"] for i in items}
    categories = {r["category"] for r in products.values()}
    require(category in categories, "allowed must name a category in catalog")
    blocked = sorted(categories - {category})
    total = sum(products[i["sku"]]["price_paise"] * i["qty"] for i in items)
    with isolated_snapshot(products):
        merchant.initialize_store(products, budget, [category], blocked, 1)
        with merchant.transaction():
            mid = next(iter(store.missions()))
            verdict = server.tool_propose_purchase(mid, items)
            actual = verdict.get("rule_id") or verdict["decision"]
            audited = store.verify_audit()["ok"] and not store.orders()
            checks = {"same_items": same_items, "decision": actual == case["expected"],
                      "total_paise": total == case["total_paise"], "audit_ok": audited}
            result = {"decision": actual, "total_paise": total, "audit_ok": audited, "same_items": same_items,
                      "matched": all(checks.values())}
            if explain:
                result["mismatches"] = [name for name, ok in checks.items() if not ok]
            return result


class InputError(ValueError):
    """A diagnostic safe to print without exposing cart contents."""

def unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise InputError("duplicate key in JSON object")
        result[key] = value
    return result

def read_json(path: Any) -> Any:
    try:
        with path.open("rb") as file:
            body = file.read(131073)
    except OSError as exc:
        raise InputError(f"cannot read {path.name!r}: {exc.strerror}") from exc
    if len(body) > 131072:
        raise InputError(f"{path.name!r} exceeds 128 KiB")
    try:
        return json.loads(body, object_pairs_hook=unique_keys)
    except InputError as exc:
        raise InputError(f"duplicate key in JSON object in {path.name!r}") from exc
    except json.JSONDecodeError as exc:
        raise InputError(f"invalid JSON in {path.name!r} at line {exc.lineno}, column {exc.colno}") from exc
    except (ValueError, RecursionError) as exc:
        raise InputError(f"invalid JSON in {path.name!r}") from exc


def run_case(path: Any, proposal: Any=None, explain: bool=False) -> dict[str, Any]:
    case = read_json(path)
    try:
        return replay(case, proposal, explain)
    except InputError:
        raise
    except (ValueError, TypeError, KeyError, RecursionError, OverflowError) as exc:
        raise InputError("invalid cart fixture or items: check schema, SKUs and quantities") from exc
    except OSError as exc:
        raise InputError("cannot access temporary replay storage") from exc


def run_folder(folder: Any, junit: Any=None, explain: bool=False) -> int:
    try:
        cases = sorted(p for p in folder.iterdir() if p.suffix.lower() == ".json" and p.is_file())
    except OSError as exc:
        raise InputError(f"cannot list fixtures: {exc.strerror}") from exc
    if not cases:
        raise InputError("no .json fixtures in directory")
    suite = None
    if junit is not None:
        try:
            if junit.exists() and any(junit.samefile(path) for path in cases):
                raise InputError("JUnit report cannot overwrite a fixture")
        except OSError as exc:
            raise InputError("cannot access JUnit report path") from exc
        suite = ElementTree.Element("testsuite", name="sellable-replay")
    matched = 0
    for path in cases:
        try:
            result = run_case(path, explain=explain)
        except InputError as exc:
            result = {"matched": False, "error": str(exc)}
        matched += int(result["matched"])
        print(json.dumps({"file": path.name, **result}))
        if suite is not None:
            name = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", "\ufffd", path.name)
            case = ElementTree.SubElement(suite, "testcase", name=name)
            if "error" in result:
                ElementTree.SubElement(case, "error", message="invalid cart fixture")
            elif not result["matched"]:
                ElementTree.SubElement(case, "failure", message="cart replay mismatch")
    failed = len(cases) - matched
    print(json.dumps({"summary": {"matched": matched, "failed": failed}}))
    if suite is not None:
        suite.attrib.update(tests=str(len(cases)),
                            failures=str(len(suite.findall("testcase/failure"))),
                            errors=str(len(suite.findall("testcase/error"))))
        try:
            ElementTree.ElementTree(suite).write(junit, encoding="utf-8", xml_declaration=True)
        except OSError as exc:
            raise InputError("cannot write JUnit report") from exc
    return int(failed > 0)


def main() -> int | None:
    parser = argparse.ArgumentParser(prog="sellable-replay", description=__doc__)
    parser.add_argument("fixture", type=Path, help="A cart-v1 file or directory of .json fixtures")
    parser.add_argument("--proposal", type=Path, help="Compare an agent's SKU/quantity array with this baseline")
    parser.add_argument("--explain", action="store_true",
                        help="add 'mismatches', the names of the comparisons that failed")
    parser.add_argument("--version", action="version", help="print the installed version and exit",
                        version=f"%(prog)s {server.SERVER_INFO['version']}")
    parser.add_argument("--junit", type=Path, metavar="PATH", help="Write a JUnit XML report for a directory of fixtures")
    args = parser.parse_args()
    try:
        if args.fixture.is_dir():
            if args.proposal:
                parser.error("--proposal requires a single fixture file")
            return run_folder(args.fixture, args.junit, args.explain)
        if args.junit is not None:
            parser.error("--junit requires a fixture directory")
        proposal = read_json(args.proposal) if args.proposal else None
        if args.proposal and not isinstance(proposal, list):
            parser.error("invalid proposal: expected a JSON array of SKU and quantity objects")
        result = run_case(args.fixture, proposal, args.explain)
    except InputError as exc:
        parser.error(str(exc))
    except OSError as exc:
        parser.error(f"cannot access fixture: {exc.strerror}")
    print(json.dumps(result))
    return 0 if result["matched"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
