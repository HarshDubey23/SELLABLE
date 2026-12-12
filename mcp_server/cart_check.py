"""Offline, independent basket checks. No access to persisted missions or checkout."""

from __future__ import annotations

import csv
import json
import secrets
import sys
from dataclasses import asdict, replace
from html import escape
from pathlib import Path

from apps.api.gateway import engine
from apps.api.gateway.types import Mission, Proposal, ProposalItem, canonical_json
from mcp_server import store

FIELDS = {"sku", "category", "price_paise"}
EXPECTED = {"APPROVE", "R1_BUDGET", "R2_FORBIDDEN", "R5_SCOPE"}
MAX_AMOUNT = 10**12


def label(value):
    if (
        not isinstance(value, str)
        or not value.isprintable()
        or not value.strip()
        or value != value.strip()
    ):
        raise ValueError(
            "expected nonempty text without surrounding whitespace or control characters"
        )
    return value


def positive(value, field):
    if type(value) is not int or not 1 <= value <= MAX_AMOUNT:
        raise ValueError(f"{field} must be an integer from 1 to {MAX_AMOUNT}")
    return value


def catalog(path):
    products = {}
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = csv.DictReader(f, strict=True)
        if not rows.fieldnames or set(rows.fieldnames) != FIELDS or len(rows.fieldnames) != 3:
            raise ValueError(f"{path}: expected sku,category,price_paise header")
        for row in rows:
            try:
                sku = label(row["sku"])
                if sku in products:
                    raise ValueError(f"duplicate SKU {sku}")
                price = label(row["price_paise"])
                if None in row or not price.isascii() or not price.isdecimal():
                    raise ValueError("expected three columns and an integer price_paise")
                amount = positive(int(price), "price_paise")
                products[sku] = dict(
                    category=label(row["category"]),
                    price_paise=amount,
                    floor_paise=amount,
                    ceiling_paise=amount,
                )
            except ValueError as error:
                raise ValueError(f"{path} line {rows.line_num}: {error}") from error
    if not products:
        raise ValueError(f"{path}: empty catalog")
    return products


def unique_fields(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON field {key!r}")
        obj[key] = value
    return obj


def validate(case):
    required = {"name", "limit_paise", "allow", "items", "expect"}
    if not isinstance(case, dict) or set(case) - {"forbid"} != required:
        raise ValueError("expected name, limit_paise, allow, items, expect and optional forbid")
    label(case["name"])
    positive(case["limit_paise"], "limit_paise")
    if label(case["expect"]) not in EXPECTED:
        raise ValueError(f"expect must be one of {sorted(EXPECTED)}")
    for key in ("allow", "forbid"):
        values = case.get(key, [])
        if not isinstance(values, list) or (key == "allow" and not values):
            raise ValueError(f"invalid category list: {key}")
        for value in values:
            label(value)
    if not isinstance(case["items"], list) or not case["items"]:
        raise ValueError("items must be a nonempty list")
    for item in case["items"]:
        if not isinstance(item, dict) or set(item) != {"sku", "qty"}:
            raise ValueError("each item must contain only sku and qty")
        label(item["sku"])
        positive(item["qty"], "qty")


def evaluate(case, products, key):
    # Synthetic mission and fixed clock: a policy check never creates a live approval.
    mission = Mission(
        "offline",
        case["name"],
        case["limit_paise"],
        tuple(case["allow"]),
        tuple(case.get("forbid", [])),
        1.0,
        expires_at=2,
    )
    fields = asdict(mission)
    del fields["signature"]
    mission = replace(mission, signature=store.sign(canonical_json(fields), key))
    items = []
    for item in case["items"]:
        sku = item["sku"]
        if sku not in products:
            raise ValueError(f"unknown SKU {sku!r}")
        items.append(ProposalItem(sku, item["qty"], products[sku]["price_paise"]))
    verdict = engine.evaluate(
        mission=mission,
        proposal=Proposal(mission.mission_id, tuple(items)),
        catalog=products,
        verify_fn=store.verify_fn(key),
        now_ts=1,
        merchant_id="offline",
        allowlist=frozenset({"offline"}),
        state={},
    )
    return {
        "actual": verdict.rule_id or verdict.decision.value,
        "reason": verdict.reason,
        "total_paise": sum(i.qty * i.price_paise for i in items),
    }


def differences(items, base, proposed):
    for item in items:
        sku, qty = item["sku"], item["qty"]
        old, new = base[sku], proposed[sku]
        if old != new:
            yield {
                "sku": sku,
                "qty": qty,
                "from_category": old["category"],
                "to_category": new["category"],
                "delta_paise": (new["price_paise"] - old["price_paise"]) * qty,
            }


def check(source, cases, candidate=None):
    base = catalog(source)
    proposed = catalog(candidate) if candidate else None
    tests = json.loads(Path(cases).read_text(encoding="utf-8-sig"), object_pairs_hook=unique_fields)
    if not isinstance(tests, list) or not tests:
        raise ValueError("expected a nonempty JSON array of cases")
    key = secrets.token_bytes(32)
    results = []
    seen = set()
    for index, case in enumerate(tests, 1):
        try:
            validate(case)
            if case["name"] in seen:
                raise ValueError("duplicate case name")
            seen.add(case["name"])
            before = evaluate(case, base, key)
            after = evaluate(case, proposed, key) if proposed else before
            results.append(
                {
                    "name": case["name"],
                    "limit_paise": case["limit_paise"],
                    "expected": case["expect"],
                    "baseline": before if proposed else None,
                    "item_changes": list(differences(case["items"], base, proposed))
                    if proposed
                    else [],
                    **after,
                    "changed": before["actual"] != after["actual"],
                    "passed": after["actual"] == case["expect"],
                }
            )
        except ValueError as error:
            raise ValueError(f"case {index}: {error}") from error
    return {
        "cases": results,
        "failed": sum(not r["passed"] for r in results),
        "changed": sum(r["changed"] for r in results),
    }


def money(n):
    return f"INR {n // 100:,}.{n % 100:02d}"


def changes(row):
    for item in row["item_changes"]:
        amount = item["delta_paise"]
        details = []
        if amount:
            details.append(("+" if amount > 0 else "-") + money(abs(amount)))
        if item["from_category"] != item["to_category"]:
            details.append(f"{item['from_category']} -> {item['to_category']}")
        yield f"{item['qty']} x {item['sku']}  {', '.join(details)}"


def lines(report):
    for r in report["cases"]:
        before = r["baseline"]
        old = f"{money(before['total_paise'])} {before['actual']} -> " if before else ""
        yield (
            f"{'PASS' if r['passed'] else 'FAIL'}  {r['name']}  "
            f"{old}{money(r['total_paise'])} {r['actual']} "
            f"(limit {money(r['limit_paise'])}, expected {r['expected']})"
        )
        for change in changes(r):
            yield f"      {change}"


def render(report):
    rows = []
    for r in sorted(report["cases"], key=lambda row: row["passed"]):
        old = r["baseline"]
        prior = f"{money(old['total_paise'])}<br>{escape(old['actual'])}" if old else "—"
        tag = "Match" if r["passed"] else "Review"
        delta = r["limit_paise"] - r["total_paise"]
        margin = f"{money(abs(delta))} {'over' if delta < 0 else 'left'}"
        detail = "".join("<br>" + escape(change) for change in changes(r))
        rows.append(f"""<tr><td><b>{escape(r["name"])}</b><br>Expected {escape(r["expected"])}{detail}</td>
        <td>{prior}</td><td>{money(r["total_paise"])}<br>{escape(r["actual"])}</td>
        <td>{money(r["limit_paise"])}<br>{margin}</td>
        <td><strong class="{tag}">{tag}</strong><br>{escape(r["reason"])}</td></tr>""")
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
    <title>SELLABLE · Cart decisions</title><style>
    *{{box-sizing:border-box}}body{{background:#f4f6f3;color:#162e28;margin:5vw auto;padding:0 4vw;
    max-width:1250px;font:16px/1.55 system-ui}}header{{border-top:4px solid;padding-top:18px;
    font-weight:700;letter-spacing:.14em}}h1{{font-size:clamp(30px,5vw,56px);line-height:1.1;
    margin-bottom:16px;letter-spacing:-.045em}}section{{overflow:auto;margin:32px 0}}
    table{{width:100%;border-collapse:collapse;background:white;text-align:left;min-width:830px}}
    th,td{{padding:16px;border-bottom:1px solid #dde4de;vertical-align:top;overflow-wrap:anywhere}}
    th{{background:#163c32;color:white}}td{{color:#485952;font-size:14px}}b{{color:#162e28;font-size:16px}}
    .Review{{color:#a43410}}.Match{{color:#126547}}tr:has(.Review){{background:#fff4e6}}
    </style><header>SELLABLE / CART CHECK</header><h1>Which baskets still qualify?</h1>
    <p>{len(rows)} cases · {report["failed"]} mismatches · {report["changed"]} changed decisions</p>
    <section><table><thead><tr><th>Basket</th><th>Baseline</th><th>Evaluated</th><th>Limit</th>
    <th>Result</th></tr></thead><tbody>{"".join(rows)}</tbody></table></section>
    <p>Match means the decision agrees with the expected outcome. A rejection can be a match.
    Rule messages use paise. Each basket starts with a fresh limit.</p>
    <footer>Offline simulation · No approvals issued or orders placed</footer></html>"""


def run(args):
    try:
        result = check(args.catalog, args.cases, args.compare)
        if args.html:
            with open(args.html, "x", encoding="utf-8") as out:
                out.write(render(result))
    except (OSError, ValueError, csv.Error, RecursionError) as error:
        print(f"check: {error}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(*lines(result), sep="\n")
        print(
            f"{len(result['cases'])} cases, {result['failed']} mismatches, "
            f"{result['changed']} decisions changed. No orders placed."
        )
    return int(bool(result["failed"]))
