"""End-to-end tests for the SELLABLE MCP server, driven over real stdio JSON-RPC."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


class Client:
    def __init__(self, home: Path):
        env = {**os.environ, "SELLABLE_HOME": str(home), "PYTHONPATH": str(ROOT)}
        self.p = subprocess.Popen([sys.executable, "-m", "mcp_server.server"], cwd=ROOT, env=env,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                  encoding="utf-8")
        self.n = 0

    def call(self, method: str, params: dict | None = None) -> dict:
        self.n += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method,
                                       "params": params or {}}) + "\n")
        self.p.stdin.flush()
        return json.loads(self.p.stdout.readline())

    def tool(self, name: str, **args) -> dict:
        r = self.call("tools/call", {"name": name, "arguments": args})
        assert "result" in r, r
        return r["result"]["structuredContent"]

    def close(self) -> None:
        self.p.stdin.close()
        self.p.wait(timeout=10)


def cli(home: Path, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "SELLABLE_HOME": str(home), "PYTHONPATH": str(ROOT)}
    return subprocess.run([sys.executable, "-m", "mcp_server.server", *args], cwd=ROOT, env=env,
                          capture_output=True, text=True, encoding="utf-8")


@pytest.mark.parametrize("args", [
    ["mission", "new", "--budget", "2000", "--category", "book"],
    ["mission", "new", "--budget", "2000"],
    ["mission", "new", "--budget", "2000", "--category", "books", "--hours", "100000"],
    ["mission", "new", "--from", "nofile.json"],
])
def test_mission_new_errors_show_the_mission_new_usage(tmp_path, args):
    args = [a if a != "nofile.json" else str(tmp_path / "nofile.json") for a in args]
    r = cli(tmp_path, *args)
    assert r.returncode == 2, r.stderr
    assert "usage: sellable-mcp mission new" in r.stderr
    assert "usage: sellable-mcp [" not in r.stderr
    assert not (tmp_path / "missions.json").exists()


def test_cli_mission_new_prints_json_on_stdout(tmp_path):
    r = cli(tmp_path, "mission", "new", "--budget", "100", "--category", "books")
    assert r.returncode == 0, r.stderr
    mission_id = json.loads(r.stdout)["mission_id"]
    assert mission_id
    assert r.stderr.strip() == f"Signed. Your agent can now shop inside mission {mission_id}."


def test_cli_mission_new_drops_repeated_categories_and_forbids(tmp_path):
    r = cli(tmp_path, "mission", "new", "--budget", "100",
            "--category", "books", "--category", "books",
            "--forbid", "electronics", "--forbid", "electronics")
    assert r.returncode == 0, r.stderr
    mission = json.loads(r.stdout)
    assert mission["intent"] == "Buy books items within ₹100"
    assert mission["allowed_categories"] == ["books"]
    assert mission["forbidden_categories"] == ["electronics"]


def test_cli_mission_new_keeps_first_category_order(tmp_path):
    r = cli(tmp_path, "mission", "new", "--budget", "100",
            "--category", "stationery", "--category", "books", "--category", "stationery",
            "--forbid", "groceries", "--forbid", "electronics", "--forbid", "groceries")
    assert r.returncode == 0, r.stderr
    mission = json.loads(r.stdout)
    assert mission["intent"] == "Buy stationery, books items within ₹100"
    assert mission["allowed_categories"] == ["books", "stationery"]
    assert mission["forbidden_categories"] == ["electronics", "groceries"]


@pytest.mark.parametrize("paise, expected", [
    (0, "₹0.00"),
    (9_900, "₹99.00"),
    (99_999, "₹999.99"),
    (100_000, "₹1,000.00"),
    (9_999_999, "₹99,999.99"),
    (10_000_000, "₹1,00,000.00"),
    (100_000_000, "₹10,00,000.00"),
    (1_000_000_000, "₹1,00,00,000.00"),
    (-1, "₹-0.01"),
    (10_000_000_000_000_001, "₹10,00,00,00,00,00,000.01"),
])
def test_inr_groups_rupees_and_preserves_paise(paise, expected):
    from mcp_server.server import _inr
    assert _inr(paise) == expected


@pytest.mark.parametrize("budget, paise, expected", [
    ("100000", 10_000_000, "₹1,00,000"),
    ("100000.05", 10_000_005, "₹1,00,000.05"),
])
def test_default_mission_intent_uses_indian_grouping(tmp_path, budget, paise, expected):
    r = cli(tmp_path, "mission", "new", "--budget", budget, "--category", "books")
    assert r.returncode == 0, r.stderr
    mission = json.loads(r.stdout)
    assert mission["budget_paise"] == paise
    assert mission["intent"] == f"Buy books items within {expected}"


@pytest.mark.parametrize(("intent", "expected"), [
    ("", "Buy books items within ₹100"),
    ("   ", "Buy books items within ₹100"),
    ("  Buy a gift  ", "  Buy a gift  "),
])
def test_cli_mission_intent_uses_default_for_blank_input(tmp_path, intent, expected):
    result = cli(tmp_path, "mission", "new", "--budget", "100", "--category", "books", "--intent", intent)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["intent"] == expected


def test_cli_mission_intent_limit_accepts_500_and_refuses_501(tmp_path):
    refused = cli(tmp_path, "mission", "new", "--budget", "500", "--category", "books", "--intent", "x" * 501)
    assert refused.returncode == 2
    assert "--intent" in refused.stderr and "500" in refused.stderr
    assert not (tmp_path / "missions.json").exists()
    assert not (tmp_path / "audit.jsonl").exists()

    accepted = cli(tmp_path, "mission", "new", "--budget", "500", "--category", "books", "--intent", "x" * 500)
    assert accepted.returncode == 0, accepted.stderr
    assert json.loads(accepted.stdout)["intent"] == "x" * 500


def test_cli_mission_new_deduplicates_categories_and_forbid_in_order(tmp_path):
    r = cli(
        tmp_path,
        "mission", "new",
        "--budget", "100",
        "--category", "stationery",
        "--category", "books",
        "--category", "stationery",
        "--forbid", "electronics",
        "--forbid", "cricket",
        "--forbid", "electronics",
    )
    assert r.returncode == 0, r.stderr
    mission = json.loads(r.stdout)
    assert mission["allowed_categories"] == ["books", "stationery"]
    assert mission["forbidden_categories"] == ["cricket", "electronics"]
    assert mission["intent"] == "Buy stationery, books items within ₹100"

    r_single = cli(tmp_path, "mission", "new", "--budget", "100", "--category", "books", "--category", "books")
    assert r_single.returncode == 0, r_single.stderr
    single = json.loads(r_single.stdout)
    assert single["allowed_categories"] == ["books"]
    assert single["intent"] == "Buy books items within ₹100"


@pytest.fixture
def setup(tmp_path):
    r = cli(tmp_path, "mission", "new", "--budget", "2000", "--category", "books",
            "--forbid", "electronics", "--hours", "1")
    assert r.returncode == 0, r.stderr
    mid = next(iter(json.loads((tmp_path / "missions.json").read_text(encoding="utf-8"))))
    c = Client(tmp_path)
    init = c.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": "pytest", "version": "0"}})
    assert init["result"]["protocolVersion"] == "2025-06-18"
    yield c, mid, tmp_path
    c.close()


def cheapest(c: Client, category: str) -> str:
    rs = c.tool("search_catalog", category=category, max_results=25)["results"]
    return min(rs, key=lambda x: x["price_paise"])["sku"]


def test_search_pages_cover_catalog_once(setup):
    from apps.api.products import CATALOG

    c, _, _ = setup
    args = {"query": "", "max_results": 25}
    seen = []
    for start in range(0, len(CATALOG), 25):
        page = c.tool("search_catalog", **args)
        assert page["count"] == len(CATALOG)
        assert len(page["results"]) == min(25, len(CATALOG) - start)
        seen.extend(p["sku"] for p in page["results"])
        if start + 25 < len(CATALOG):
            args["cursor"] = page["next_cursor"]
        else:
            assert "next_cursor" not in page
    assert sorted(seen) == sorted(CATALOG)


@pytest.mark.parametrize("limit", [-3, 0, 26, 100_000])
def test_search_rejects_out_of_range_limits(setup, limit):
    c, _, _ = setup
    params = {"name": "search_catalog", "arguments": {"max_results": limit}}
    result = c.call("tools/call", params)["result"]
    assert result["isError"]
    assert "max_results" in result["content"][0]["text"]


@pytest.mark.parametrize("limit", [1, 8, 25])
def test_search_accepts_in_range_limits(setup, limit):
    c, _, _ = setup
    assert len(c.tool("search_catalog", max_results=limit)["results"]) == limit


@pytest.mark.parametrize("cursor", ["not-base64!", "YWJj", "LTE="])
def test_search_rejects_invalid_cursor(setup, cursor):
    c, _, _ = setup
    result = c.call("tools/call", {"name": "search_catalog", "arguments": {"cursor": cursor}})["result"]
    assert result["isError"]
    assert "invalid cursor" in result["structuredContent"]["error"].lower()


@pytest.mark.parametrize("query", ["चाय", "شاي", "₹", "!!!"])
def test_search_nonempty_query_without_words_returns_no_results(setup, query):
    c, _, _ = setup
    assert c.tool("search_catalog", query=query, max_results=1) == {
        "count": 0, "results": [],
    }


@pytest.mark.parametrize("query", ["", "   "])
def test_search_blank_query_still_lists_catalog(setup, query):
    from apps.api.products import CATALOG

    c, _, _ = setup
    page = c.tool("search_catalog", query=query, max_results=1)
    assert page["count"] == len(CATALOG)
    assert len(page["results"]) == 1
    assert "next_cursor" in page


def test_search_returns_real_skus(setup):
    c, _, _ = setup
    res = c.tool("search_catalog", query="bat", max_results=3)["results"]
    assert res and all(r["sku"] for r in res)
    assert c.tool("get_product", sku=res[0]["sku"])["sku"] == res[0]["sku"]


@pytest.mark.parametrize("singular,plural", [
    ("novel", "novels"),
    ("laptop", "laptops"),
    ("notebook", "notebooks"),
    ("cricket bat", "cricket bats"),
])
def test_plural_query_matches_singular(setup, singular, plural):
    c, _, _ = setup
    one = [r["sku"] for r in c.tool("search_catalog", query=singular, max_results=25)["results"]]
    many = [r["sku"] for r in c.tool("search_catalog", query=plural, max_results=25)["results"]]
    assert one and one == many


def test_glass_and_glasses_are_not_over_stemmed(setup):
    c, _, _ = setup
    glass = [r["sku"] for r in c.tool("search_catalog", query="glass", max_results=25)["results"]]
    glasses = [r["sku"] for r in c.tool("search_catalog", query="glasses",
                                       max_results=25)["results"]]
    assert glass and glass == glasses


def test_category_is_case_insensitive(setup):
    c, _, _ = setup
    lower = c.tool("search_catalog", category="books")["count"]
    upper = c.tool("search_catalog", category="Books")["count"]
    assert lower == upper == 38


def test_unknown_category_lists_valid_ones(setup):
    c, _, _ = setup
    r = c.tool("search_catalog", category="book")
    assert r["count"] == 0 and r["results"] == []
    assert "books" in r["hint"] and "books" in r["valid_categories"]


def test_search_plural_queries(setup):
    c, _, _ = setup
    for singular, plural in (("novel", "novels"), ("laptop", "laptops"),
                             ("notebook", "notebooks"), ("cricket bat", "cricket bats"),
                             ("glass", "glasses")):
        expected = c.tool("search_catalog", query=singular, max_results=25)
        assert expected["count"] or singular == "glass"
        assert c.tool("search_catalog", query=plural, max_results=25) == expected


@pytest.mark.parametrize(
    ("singular", "plural"),
    [
        # plurals the suffix rules get wrong
        ("lens", "lenses"), ("shelf", "shelves"), ("hoodie", "hoodies"),
        ("selfie", "selfies"), ("mouse", "mice"), ("size", "sizes"),
        ("foot", "feet"), ("child", "children"),
        # regular plurals the exceptions must not break
        ("glove", "gloves"), ("sleeve", "sleeves"), ("case", "cases"),
    ],
)
def test_search_irregular_plural_queries(setup, singular, plural):
    c, _, _ = setup
    expected = c.tool("search_catalog", query=singular, max_results=25)
    assert expected["count"] > 0
    assert c.tool("search_catalog", query=plural, max_results=25) == expected


def test_search_category_help(setup):
    c, _, _ = setup
    books = c.tool("search_catalog", category="books")
    assert books["count"] > 0
    assert c.tool("search_catalog", category="Books") == books
    missing = c.tool("search_catalog", category="book")
    assert missing["count"] == 0 and missing["results"] == []
    assert "books" in missing["hint"]


def test_happy_path_and_single_use(setup):
    c, mid, _ = setup
    sku = cheapest(c, "books")
    ok = c.tool("propose_purchase", mission_id=mid, items=[{"sku": sku, "qty": 1}])
    assert ok["decision"] == "APPROVE" and ok["approval_id"]
    order = c.tool("place_order", approval_id=ok["approval_id"])
    assert order["status"] == "PAID" and order["payee"] == "SELLABLE-DEMO"
    assert c.tool("place_order", approval_id=ok["approval_id"])["status"] == "REFUSED"
    m = c.tool("list_missions")["missions"][0]
    assert m["remaining_paise"] == 200000 - order["amount_paise"]


def test_scope_budget_and_unknown_inputs_rejected(setup):
    c, mid, _ = setup
    valid = {"sku": cheapest(c, "books"), "qty": 1}
    for invalid in ([], [valid, valid], [valid] * 21, [dict(valid, qty=True)],
                    [dict(valid, qty=1.5)], [dict(valid, qty=0)], [dict(valid, qty=51)],
                    [dict(valid, amount=1)], [{"sku": valid["sku"]}]):
        result = c.tool("propose_purchase", mission_id=mid, items=invalid)
        assert result["decision"] == "REJECT" and result["rule_id"] == "INVALID_BASKET"
        assert "approval_id" not in result
    assert c.tool("propose_purchase", mission_id=mid,
                  items=[{"sku": cheapest(c, "cricket"), "qty": 1}])["decision"] == "REJECT"
    assert c.tool("propose_purchase", mission_id=mid,
                  items=[{"sku": cheapest(c, "books"), "qty": 50}])["rule_id"] == "R1_BUDGET"
    assert c.tool("propose_purchase", mission_id="m_fake",
                  items=[{"sku": cheapest(c, "books"), "qty": 1}])["rule_id"] == "UNKNOWN_MISSION"
    assert c.tool("propose_purchase", mission_id=mid,
                  items=[{"sku": "NOPE-1", "qty": 1}])["rule_id"] == "UNKNOWN_SKU"


def test_cumulative_spend_is_enforced(setup):
    c, mid, _ = setup
    sku = cheapest(c, "books")
    price = c.tool("get_product", sku=sku)["price_paise"]
    k = (200000 // price) // 2 + 1  # one basket fits the budget, two baskets do not
    first = c.tool("propose_purchase", mission_id=mid, items=[{"sku": sku, "qty": k}])
    assert first["decision"] == "APPROVE", first
    assert c.tool("place_order", approval_id=first["approval_id"])["status"] == "PAID"
    again = c.tool("propose_purchase", mission_id=mid, items=[{"sku": sku, "qty": k}])
    assert again["decision"] == "REJECT" and again["rule_id"] == "SPEND"



@pytest.mark.parametrize("items, reason, hint", [
    ([{"sku": "BOOK-002", "qty": 4}], "BOOK-002 (asked 4, 3 left)", "smaller quantity"),
    ([{"sku": "BOOK-007", "qty": 1}], "BOOK-007 (asked 1, 0 left)", "another product"),
    ([{"sku": "BOOK-002", "qty": 4}, {"sku": "BOOK-007", "qty": 1}],
     "BOOK-002 (asked 4, 3 left), BOOK-007 (asked 1, 0 left)", "another product"),
])
def test_stock_refusal_lists_shortages_without_approval(setup, items, reason, hint):
    c, mid, home = setup
    sold = [{"sku": sku, "qty": c.tool("get_product", sku=sku)["stock_left"] - left}
            for sku, left in (("BOOK-002", 3), ("BOOK-007", 0))]
    orders = {"previous": {"mission_id": "other", "items": sold}}
    (home / "orders.json").write_text(json.dumps(orders), encoding="utf-8")

    result = c.tool("propose_purchase", mission_id=mid, items=items)
    assert result["decision"] == "REJECT"
    assert result["rule_id"] == "STOCK"
    assert result["reason"] == f"not enough stock: {reason}"
    assert hint in result["hint"]
    assert "approval_id" not in result
    approvals = home / "approvals.json"
    assert not approvals.exists() or json.loads(approvals.read_text(encoding="utf-8")) == {}


def test_two_approvals_cannot_sell_more_than_the_stock(tmp_path):
    # Approvals do not reserve stock, so place_order checks it again (issue #39).
    r = cli(tmp_path, "mission", "new", "--budget", "20000", "--category", "books", "--hours", "1")
    assert r.returncode == 0, r.stderr
    mid = next(iter(json.loads((tmp_path / "missions.json").read_text(encoding="utf-8"))))
    c = Client(tmp_path)
    try:
        c.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                              "clientInfo": {"name": "pytest", "version": "0"}})
        rs = c.tool("search_catalog", category="books", max_results=25)["results"]
        sku = min((x for x in rs if x["stock_left"] > 0),
                  key=lambda x: x["price_paise"] * x["stock_left"])["sku"]
        stock = c.tool("get_product", sku=sku)["stock_left"]
        a = c.tool("propose_purchase", mission_id=mid, items=[{"sku": sku, "qty": stock}])
        b = c.tool("propose_purchase", mission_id=mid, items=[{"sku": sku, "qty": stock}])
        assert a["decision"] == b["decision"] == "APPROVE", (a, b)
        assert c.tool("place_order", approval_id=a["approval_id"])["status"] == "PAID"
        second = c.tool("place_order", approval_id=b["approval_id"])
        assert second == {"status": "REFUSED", "reason": "stock no longer available"}
        assert c.tool("get_product", sku=sku)["stock_left"] == 0
    finally:
        c.close()
    orders = json.loads((tmp_path / "orders.json").read_text(encoding="utf-8"))
    assert sum(i["qty"] for o in orders.values() for i in o["items"] if i["sku"] == sku) == stock
    approvals = json.loads((tmp_path / "approvals.json").read_text(encoding="utf-8"))
    assert approvals[b["approval_id"]]["used"] is False  # the refused approval stays unused
    log = (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    entries = [json.loads(line) for line in log.splitlines()]
    assert sum(e["body"]["type"] == "ORDER" for e in entries) == 1


def _fill_half_plus_one(c: Client, mid: str) -> tuple[str, int, int]:
    sku = cheapest(c, "books")
    price = c.tool("get_product", sku=sku)["price_paise"]
    return sku, price, (200000 // price) // 2 + 1  # one basket fits the budget, two do not


def test_unused_approvals_reserve_budget(setup):
    c, mid, home = setup
    sku, price, k = _fill_half_plus_one(c, mid)
    first = c.tool("propose_purchase", mission_id=mid, items=[{"sku": sku, "qty": k}])
    assert first["decision"] == "APPROVE", first
    # Nothing is paid yet, but the first approval already holds k * price.
    again = c.tool("propose_purchase", mission_id=mid, items=[{"sku": sku, "qty": k}])
    assert again["decision"] == "REJECT" and again["rule_id"] == "SPEND", again
    assert "approval_id" not in again and "unused approvals" in again["reason"]
    assert len(json.loads((home / "approvals.json").read_text(encoding="utf-8"))) == 1
    # A basket that fits next to the reservation is still approved.
    small = c.tool("propose_purchase", mission_id=mid, items=[{"sku": sku, "qty": 1}])
    assert small["decision"] == "APPROVE", small
    # Paying the first approval moves its amount from pending to spent, without counting it twice.
    assert c.tool("place_order", approval_id=first["approval_id"])["status"] == "PAID"
    m = c.tool("list_missions")["missions"][0]
    assert m["remaining_paise"] == 200000 - (k + 1) * price


def test_expired_approval_releases_its_reservation(setup):
    c, mid, home = setup
    sku, _, k = _fill_half_plus_one(c, mid)
    first = c.tool("propose_purchase", mission_id=mid, items=[{"sku": sku, "qty": k}])
    f = home / "approvals.json"
    apvs = json.loads(f.read_text(encoding="utf-8"))
    apvs[first["approval_id"]]["expires_at"] = 0
    f.write_text(json.dumps(apvs), encoding="utf-8")
    again = c.tool("propose_purchase", mission_id=mid, items=[{"sku": sku, "qty": k}])
    assert again["decision"] == "APPROVE", again
    assert c.tool("place_order", approval_id=first["approval_id"])["status"] == "REFUSED"


def test_denied_approval_releases_its_reservation(setup):
    # A merchant reviewer's DENIED approval can never be placed, so it must not hold budget.
    c, mid, home = setup
    sku, _, k = _fill_half_plus_one(c, mid)
    first = c.tool("propose_purchase", mission_id=mid, items=[{"sku": sku, "qty": k}])
    f = home / "approvals.json"
    apvs = json.loads(f.read_text(encoding="utf-8"))
    apvs[first["approval_id"]]["review"] = "DENIED"
    f.write_text(json.dumps(apvs), encoding="utf-8")
    again = c.tool("propose_purchase", mission_id=mid, items=[{"sku": sku, "qty": k}])
    assert again["decision"] == "APPROVE", again
    assert c.tool("list_missions")["missions"][0]["pending"] == f"₹{k * c.tool('get_product', sku=sku)['price_paise'] / 100:,.2f}"


def _edit_approval(home, approval_id, **changes):
    f = home / "approvals.json"
    apvs = json.loads(f.read_text(encoding="utf-8"))
    apvs[approval_id].update(changes)
    f.write_text(json.dumps(apvs), encoding="utf-8")


def test_a_lost_approval_id_is_found_and_placed_once(setup):
    c, mid, home = setup
    sku, price, k = _fill_half_plus_one(c, mid)
    basket = [{"sku": sku, "qty": k}]
    lost = c.tool("propose_purchase", mission_id=mid, items=basket)["approval_id"]
    # Without the id the agent is stuck: the same basket no longer fits, and the hint says where to look.
    again = c.tool("propose_purchase", mission_id=mid, items=basket)
    assert again["rule_id"] == "SPEND" and "list_approvals" in again["hint"]
    before = {p.name: p.read_bytes() for p in home.iterdir() if p.suffix in (".json", ".jsonl")}
    found, = c.tool("list_approvals", mission_id=f" {mid} ")["approvals"]
    assert {p.name: p.read_bytes() for p in home.iterdir() if p.suffix in (".json", ".jsonl")} == before
    assert 0 < found.pop("expires_in_seconds") <= 600
    # The whole record, so a hash or signature added later fails here.
    assert found == {"approval_id": lost, "decision": "APPROVE", "items": basket,
                     "amount_paise": k * price, "amount": f"₹{k * price / 100:,.2f}"}
    assert c.tool("place_order", approval_id=found["approval_id"])["status"] == "PAID"
    assert c.tool("list_approvals", mission_id=mid) == {"approvals": []}
    assert len(c.tool("list_orders", mission_id=mid)["orders"]) == 1


@pytest.mark.parametrize("change", [{"used": True}, {"expires_at": 0}, {"review": "DENIED"}])
def test_list_approvals_hides_what_cannot_be_placed(setup, change):
    c, mid, home = setup
    items = [{"sku": cheapest(c, "books"), "qty": 1}]
    closed, still_open = (c.tool("propose_purchase", mission_id=mid, items=items)["approval_id"]
                          for _ in range(2))
    _edit_approval(home, closed, **change)
    assert [a["approval_id"] for a in c.tool("list_approvals", mission_id=mid)["approvals"]] == [still_open]


def test_a_mission_exhausted_by_a_lost_approval_still_lists_it(setup):
    c, _, home = setup
    sku = cheapest(c, "books")
    price = c.tool("get_product", sku=sku)["price_paise"]
    made = cli(home, "mission", "new", "--budget", str(price / 100), "--category", "books")
    mid = json.loads(made.stdout)["mission_id"]
    lost = c.tool("propose_purchase", mission_id=mid, items=[{"sku": sku, "qty": 1}])["approval_id"]
    assert next(m for m in c.tool("list_missions")["missions"] if m["mission_id"] == mid)["status"] == "exhausted"
    assert [a["approval_id"] for a in c.tool("list_approvals", mission_id=mid)["approvals"]] == [lost]


@pytest.mark.parametrize("blank", ["", "   ", "\t\n"])
def test_list_approvals_names_a_blank_mission_id(setup, blank):
    c, mid, _ = setup
    items = [{"sku": cheapest(c, "books"), "qty": 1}]
    approval_id = c.tool("propose_purchase", mission_id=mid, items=items)["approval_id"]

    def call(mission_id):
        return c.call("tools/call", {"name": "list_approvals", "arguments": {"mission_id": mission_id}})["result"]

    refused = call(blank)
    assert refused["isError"] is True
    assert refused["structuredContent"] == {"error": "mission_id must not be blank."}
    padded = call(f"  {mid}  ")
    assert padded["isError"] is False
    assert [a["approval_id"] for a in padded["structuredContent"]["approvals"]] == [approval_id]


def test_list_approvals_shows_the_mission_currency(tmp_path, monkeypatch):
    from mcp_server import server

    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    book = {"name": "Imported book", "category": "books", "price_paise": 1999, "currency": "USD",
            "floor_paise": 1999, "ceiling_paise": 1999, "stock": 5}
    monkeypatch.setattr(server, "CATALOG", {"USD-1": book})
    mid = server.store.new_mission(intent="Books", budget_paise=5000, allowed=["books"], forbidden=[],
                                   hours=1, currency="USD")["mission_id"]
    assert server.tool_propose_purchase(mid, [{"sku": "USD-1", "qty": 1}])["decision"] == "APPROVE"
    found, = server.tool_list_approvals(mid)["approvals"]
    assert (found["amount"], found["currency"]) == ("$19.99", "USD")


def test_list_approvals_stays_inside_one_mission(setup):
    c, mid, home = setup
    items = [{"sku": cheapest(c, "books"), "qty": 1}]
    other = json.loads(cli(home, "mission", "new", "--budget", "2000", "--category", "books").stdout)["mission_id"]
    c.tool("propose_purchase", mission_id=mid, items=items)
    assert c.tool("list_approvals", mission_id=other) == {"approvals": []}
    assert c.tool("list_approvals", mission_id="m_nope") == {"error": "unknown mission m_nope"}


@pytest.mark.parametrize("change", [{"revoked": True}, {"expires_at": 0}])
def test_list_approvals_is_empty_once_the_mission_ended(setup, change):
    c, mid, home = setup
    items = [{"sku": cheapest(c, "books"), "qty": 1}]
    approval_id = c.tool("propose_purchase", mission_id=mid, items=items)["approval_id"]
    assert len(c.tool("list_approvals", mission_id=mid)["approvals"]) == 1
    f = home / "missions.json"
    missions = json.loads(f.read_text(encoding="utf-8"))
    missions[mid].update(change)
    f.write_text(json.dumps(missions), encoding="utf-8")
    assert c.tool("list_approvals", mission_id=mid) == {"approvals": []}
    assert c.tool("place_order", approval_id=approval_id)["reason"] == "mission no longer active"


def test_list_missions_and_inspect_agree_on_remaining(setup):
    c, mid, home = setup
    sku, price, _ = _fill_half_plus_one(c, mid)
    paid = c.tool("propose_purchase", mission_id=mid, items=[{"sku": sku, "qty": 1}])
    assert c.tool("place_order", approval_id=paid["approval_id"])["status"] == "PAID"
    c.tool("propose_purchase", mission_id=mid, items=[{"sku": sku, "qty": 2}])  # left pending
    m = c.tool("list_missions")["missions"][0]
    info = json.loads(cli(home, "mission", "inspect", mid).stdout)
    assert m["remaining_paise"] == info["remaining_paise"] == 200000 - 3 * price
    assert m["pending"] == f"₹{2 * price / 100:,.2f}"


def test_list_missions_and_inspect_agree_on_status(setup):
    c, active, home = setup
    sku = cheapest(c, "books")
    price = c.tool("get_product", sku=sku)["price_paise"]

    def spent_mission() -> str:
        made = cli(home, "mission", "new", "--budget", str(price / 100), "--category", "books")
        mid = json.loads(made.stdout)["mission_id"]
        approval = c.tool("propose_purchase", mission_id=mid, items=[{"sku": sku, "qty": 1}])
        assert c.tool("place_order", approval_id=approval["approval_id"])["status"] == "PAID"
        return mid

    exhausted, revoked, expired = spent_mission(), spent_mission(), spent_mission()
    assert cli(home, "mission", "revoke", revoked).returncode == 0
    f = home / "missions.json"
    ms = json.loads(f.read_text(encoding="utf-8"))
    ms[expired]["expires_at"] = int(time.time()) - 1
    f.write_text(json.dumps(ms), encoding="utf-8")

    expected = {active: "active", exhausted: "exhausted", revoked: "revoked", expired: "expired"}
    listed = json.loads(cli(home, "mission", "list").stdout)["missions"]
    assert {m["mission_id"]: m["status"] for m in listed} == expected
    # The two calls can fall in different minutes, so the countdown may differ.
    assert ([m | {"expires_in_minutes": 0} for m in c.tool("list_missions")["missions"]]
            == [m | {"expires_in_minutes": 0} for m in listed])
    for mid, status in expected.items():
        assert json.loads(cli(home, "mission", "inspect", mid).stdout)["status"] == status.upper()


@pytest.mark.parametrize(("code", "budget", "minor", "shown"), [
    (None, "2000", 200000, "₹2,000.00"),
    ("INR", "2000", 200000, "₹2,000.00"),
    ("JPY", "1500", 1500, "¥1,500"),
    ("KWD", "12", 12000, "KWD 12.000"),
])
def test_cli_inspect_shows_the_mission_currency_like_list(tmp_path, code, budget, minor, shown):
    flags = () if code is None else ("--currency", code)
    made = cli(tmp_path, "mission", "new", "--budget", budget, "--category", "books", *flags)
    assert made.returncode == 0, made.stderr
    mid = json.loads(made.stdout)["mission_id"]
    listed = json.loads(cli(tmp_path, "mission", "list").stdout)["missions"][0]
    files = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}

    result = cli(tmp_path, "mission", "inspect", mid)

    assert result.returncode == 0, result.stderr
    info = json.loads(result.stdout)
    assert info["budget_inr"] == listed["budget"] == shown
    assert info["budget_paise"] == minor
    assert info.get("currency") == listed.get("currency") == (None if code == "INR" else code)
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == files


@pytest.fixture
def four_missions(tmp_path, monkeypatch):
    """One mission per status, read at a fixed time. Yields the store folder and {status: mission_id}."""
    from mcp_server import store

    now = 1_800_000_000
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    monkeypatch.setattr(time, "time", lambda: now)

    def sign(hours: float = 1) -> str:
        return store.new_mission(intent="Buy a book", budget_paise=10_000, allowed=["books"],
                                 forbidden=[], hours=hours)["mission_id"]

    ids = {"active": sign(), "expired": sign(hours=0.5), "revoked": sign(), "exhausted": sign()}
    missions = store.missions()
    missions[ids["revoked"]]["revoked"] = True
    store.save_missions(missions)
    store.save_orders({"ord_1": {"mission_id": ids["exhausted"], "amount_paise": 10_000}})
    # Exactly the moment the half-hour mission ends; the one-hour missions still run.
    monkeypatch.setattr(time, "time", lambda: now + 1800)
    return tmp_path, ids


def list_missions_cli(capsys, *args: str) -> dict:
    from mcp_server.cli import main

    capsys.readouterr()
    assert not main(["mission", "list", *args])
    return json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("status", ["active", "expired", "revoked", "exhausted"])
def test_mission_list_filters_by_status(four_missions, capsys, status):
    home, ids = four_missions
    before = {f.name: f.read_bytes() for f in home.iterdir() if f.suffix in (".json", ".jsonl")}
    everything = list_missions_cli(capsys)
    assert {m["status"]: m["mission_id"] for m in everything["missions"]} == ids
    assert list_missions_cli(capsys, "--status", status) == {
        "missions": [m for m in everything["missions"] if m["mission_id"] == ids[status]],
    }
    after = {f.name: f.read_bytes() for f in home.iterdir() if f.suffix in (".json", ".jsonl")}
    assert after == before


def test_mission_list_status_without_a_match_is_an_empty_list(tmp_path):
    made = cli(tmp_path, "mission", "new", "--budget", "100", "--category", "books")
    assert made.returncode == 0, made.stderr
    result = cli(tmp_path, "mission", "list", "--status", "revoked")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"missions": []}


@pytest.mark.parametrize("value", ["paused", "ACTIVE", ""])
def test_mission_list_refuses_an_unknown_status(tmp_path, value):
    result = cli(tmp_path, "mission", "list", "--status", value)
    assert result.returncode == 2
    assert result.stdout == ""
    assert "--status" in result.stderr and "exhausted" in result.stderr


def test_mission_held_by_an_unused_approval_is_exhausted_until_it_is_released(setup):
    c, _, home = setup
    sku = cheapest(c, "books")
    price = c.tool("get_product", sku=sku)["price_paise"]
    made = cli(home, "mission", "new", "--budget", str(price / 100), "--category", "books")
    mid = json.loads(made.stdout)["mission_id"]

    def status() -> str:
        return next(m["status"] for m in c.tool("list_missions")["missions"] if m["mission_id"] == mid)

    assert status() == "active"
    approval = c.tool("propose_purchase", mission_id=mid, items=[{"sku": sku, "qty": 1}])
    assert status() == "exhausted"
    f = home / "approvals.json"
    apvs = json.loads(f.read_text(encoding="utf-8"))
    apvs[approval["approval_id"]]["expires_at"] = int(time.time()) - 1
    f.write_text(json.dumps(apvs), encoding="utf-8")
    assert status() == "active"


def test_place_order_stays_the_final_budget_check(setup):
    # A reservation propose_purchase could not see (e.g. two server processes racing) must still
    # be refused at the money boundary.
    c, mid, home = setup
    sku, _, k = _fill_half_plus_one(c, mid)
    first = c.tool("propose_purchase", mission_id=mid, items=[{"sku": sku, "qty": k}])
    f = home / "approvals.json"
    apvs = json.loads(f.read_text(encoding="utf-8"))
    apvs["apv_twin"] = dict(apvs[first["approval_id"]])
    f.write_text(json.dumps(apvs), encoding="utf-8")
    assert c.tool("place_order", approval_id=first["approval_id"])["status"] == "PAID"
    twin = c.tool("place_order", approval_id="apv_twin")
    assert twin["status"] == "REFUSED" and twin["reason"] == "mission budget already used"
    assert len(c.tool("list_orders", mission_id=mid)["orders"]) == 1


def test_invalid_baskets_are_rejected_and_audited(setup):
    c, mid, home = setup
    sku = cheapest(c, "books")
    bad = [[], [{"sku": sku, "qty": 1.9}], [sku], [{"sku": sku, "qty": 51}],
           [{"sku": sku, "qty": 1}] * 21, [{"sku": sku, "qty": 1}, {"sku": sku.lower(), "qty": 2}]]
    for items in bad:
        r = c.tool("propose_purchase", mission_id=mid, items=items)
        assert r["decision"] == "REJECT" and r["rule_id"] == "INVALID_BASKET", (items, r)
        assert "approval_id" not in r
    log = (home / "audit.jsonl").read_text(encoding="utf-8")
    bodies = [json.loads(line)["body"] for line in log.splitlines()]
    assert sum(b.get("rule_id") == "INVALID_BASKET" for b in bodies) == len(bad)
    assert c.tool("verify_audit_log")["ok"] is True
    ok = c.tool("propose_purchase", mission_id=mid, items=[{"sku": sku, "qty": 1}])
    assert ok["decision"] == "APPROVE", ok


def test_invalid_basket_reason_names_the_line_and_the_mistake(setup):
    # One test per row of issue #487's table: the reason must say which line
    # is wrong and what is wrong with it, not one message for every mistake.
    c, mid, home = setup
    sku = cheapest(c, "books")
    cases = [
        ([], "the basket needs 1 to 20 lines, got 0."),
        ([{"sku": sku}], "line 1: qty is missing"),
        ([{"sku": sku, "quantity": 1}], "line 1: qty is missing; 'quantity' is not allowed"),
        ([{"sku": sku, "qty": 0}], "line 1: qty must be from 1 to 50, got 0."),
        ([{"sku": sku, "qty": 999}], "line 1: qty must be from 1 to 50, got 999."),
        ([{"sku": sku, "qty": 1.0}], "line 1: qty must be an integer from 1 to 50, got 1.0."),
        # In a longer basket the agent can tell which line to fix.
        ([{"sku": sku, "qty": 1}, {"sku": sku, "qty": 999}],
         "line 2: qty must be from 1 to 50, got 999."),
    ]
    for items, expected in cases:
        r = c.tool("propose_purchase", mission_id=mid, items=items)
        assert r["decision"] == "REJECT" and r["rule_id"] == "INVALID_BASKET", (items, r)
        assert expected in r["reason"], (items, r)
        assert "approval_id" not in r

    # A value from the agent is shown shortened, in the reply and the audit log.
    long_qty = "9" * 200
    r = c.tool("propose_purchase", mission_id=mid, items=[{"sku": sku, "qty": long_qty}])
    assert r["decision"] == "REJECT" and r["rule_id"] == "INVALID_BASKET"
    assert "line 1: qty must be an integer from 1 to 50" in r["reason"]
    assert "…" in r["reason"] and long_qty not in r["reason"]

    # A huge integer qty is shortened too, so the reason and the audit log
    # stay small; a normal value like 999 above still shows in full.
    huge_qty = int("9" * 4000)
    r = c.tool("propose_purchase", mission_id=mid, items=[{"sku": sku, "qty": huge_qty}])
    assert r["decision"] == "REJECT" and r["rule_id"] == "INVALID_BASKET"
    assert "line 1: qty must be from 1 to 50, got 9999" in r["reason"]
    assert "…" in r["reason"] and len(r["reason"]) < 100

    log = (home / "audit.jsonl").read_text(encoding="utf-8")
    assert long_qty not in log
    assert "9" * 4000 not in log
    bodies = [json.loads(line)["body"] for line in log.splitlines()]
    invalid = [b for b in bodies if b.get("rule_id") == "INVALID_BASKET"]
    assert len(invalid) == len(cases) + 2
    for body, (_, expected) in zip(invalid, cases, strict=False):
        assert expected in body["reason"]
    assert c.tool("verify_audit_log")["ok"] is True


def test_propose_purchase_rejection_reasons_name_bad_field(setup):
    c, mid, home = setup
    sku = cheapest(c, "books")
    valid_items = [{"sku": sku, "qty": 1}]

    long_justification = "x" * 501
    for bad_just in (long_justification, 123):
        r = c.tool("propose_purchase", mission_id=mid, items=valid_items, justification=bad_just)
        assert r["decision"] == "REJECT" and r["rule_id"] == "INVALID_BASKET"
        assert "justification" in r["reason"]
        assert "500" in r["reason"]

    r_mid = c.tool("propose_purchase", mission_id=123, items=valid_items, justification="ok")
    assert r_mid["decision"] == "REJECT" and r_mid["rule_id"] == "INVALID_BASKET"
    assert "mission_id" in r_mid["reason"]

    r_items = c.tool("propose_purchase", mission_id=mid, items=[], justification="ok")
    assert r_items["decision"] == "REJECT" and r_items["rule_id"] == "INVALID_BASKET"
    assert r_items["reason"] == "the basket needs 1 to 20 lines, got 0."

    log = (home / "audit.jsonl").read_text(encoding="utf-8")
    assert long_justification not in log
    bodies = [json.loads(line)["body"] for line in log.splitlines()]
    invalid = [b for b in bodies if b.get("rule_id") == "INVALID_BASKET"]
    assert len(invalid) == 4
    assert any(b.get("mission_id") is None for b in invalid)
    assert c.tool("verify_audit_log")["ok"] is True


def test_editing_the_budget_on_disk_breaks_the_signature(setup):
    c, mid, home = setup
    f = home / "missions.json"
    ms = json.loads(f.read_text(encoding="utf-8"))
    ms[mid]["budget_paise"] = 10_000_000
    f.write_text(json.dumps(ms), encoding="utf-8")
    r = c.tool("propose_purchase", mission_id=mid, items=[{"sku": cheapest(c, "books"), "qty": 1}])
    assert r["decision"] == "REJECT" and r["rule_id"] == "R9_SIGNATURE"


def _capped_mission(home: Path, cap: int | None) -> str:
    """Sign a mission with the real command; `cap` is in paise."""
    option = [] if cap is None else ["--max-item-price", f"{cap // 100}.{cap % 100:02d}"]
    r = cli(home, "mission", "new", "--budget", "100000", "--category", "books", *option)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)["mission_id"]


def _edit_mission(home: Path, mid: str, **changes) -> None:
    f = home / "missions.json"
    ms = json.loads(f.read_text(encoding="utf-8"))
    for name, value in changes.items():
        if value == "REMOVE":
            del ms[mid][name]
        else:
            ms[mid][name] = value
    f.write_text(json.dumps(ms), encoding="utf-8")


def test_item_price_cap_end_to_end(setup):
    c, plain, home = setup
    books = sorted(c.tool("search_catalog", category="books", max_results=25)["results"],
                   key=lambda p: p["price_paise"])
    at, over = books[0], books[-1]
    assert at["price_paise"] < over["price_paise"]
    mid = _capped_mission(home, at["price_paise"])

    assert "R13" in [r["id"] for r in c.tool("get_policy")["rules"]]
    listed = {m["mission_id"]: m for m in c.tool("list_missions")["missions"]}
    assert listed[mid]["max_item_price"] == at["price"]
    assert "max_item_price" not in listed[plain]

    refused = c.tool("propose_purchase", mission_id=mid, items=[{"sku": over["sku"], "qty": 1}])
    assert refused["decision"] == "REJECT" and refused["rule_id"] == "R13_ITEM_PRICE"
    assert "per-item price cap" in refused["hint"]
    assert "approval_id" not in refused

    ok = c.tool("propose_purchase", mission_id=mid, items=[{"sku": at["sku"], "qty": 2}])
    assert ok["decision"] == "APPROVE", ok
    assert c.tool("place_order", approval_id=ok["approval_id"])["status"] == "PAID"

    # The cap is checked again when the order is placed, not only when it is proposed.
    held = c.tool("propose_purchase", mission_id=mid, items=[{"sku": at["sku"], "qty": 1}])
    _edit_mission(home, mid, max_item_price_paise="REMOVE")
    late = c.tool("place_order", approval_id=held["approval_id"])
    assert late["status"] == "REFUSED" and "R9_SIGNATURE" in late["reason"]
    assert len(c.tool("list_orders", mission_id=mid)["orders"]) == 1


@pytest.mark.parametrize("cap", [10_000_000, "REMOVE", None, "abc"])
def test_editing_or_removing_the_item_cap_breaks_the_signature(setup, cap):
    c, _, home = setup
    mid = _capped_mission(home, 100)
    _edit_mission(home, mid, max_item_price_paise=cap)
    r = c.tool("propose_purchase", mission_id=mid, items=[{"sku": cheapest(c, "books"), "qty": 1}])
    assert r["decision"] == "REJECT" and r["rule_id"] == "R9_SIGNATURE"


def test_item_cap_is_stored_and_audited_only_when_set(tmp_path):
    capped, plain = (_capped_mission(tmp_path, cap) for cap in (80_000, None))
    ms = json.loads((tmp_path / "missions.json").read_text(encoding="utf-8"))
    log = (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    signed = {b["mission_id"]: b for b in (json.loads(line)["body"] for line in log)}
    for saved in (ms, signed):
        assert saved[capped]["max_item_price_paise"] == 80_000
        assert "max_item_price_paise" not in saved[plain]


def test_revoked_mission_is_refused(setup):
    c, mid, home = setup
    ok = c.tool("propose_purchase", mission_id=mid, items=[{"sku": cheapest(c, "books"), "qty": 1}])
    assert cli(home, "mission", "revoke", mid).returncode == 0
    assert c.tool("place_order", approval_id=ok["approval_id"])["status"] == "REFUSED"
    again = c.tool("propose_purchase", mission_id=mid,
                   items=[{"sku": cheapest(c, "books"), "qty": 1}])
    assert again["decision"] == "REJECT"


def test_cli_mission_revoke_is_idempotent(setup):
    c, mid, home = setup
    first = cli(home, "mission", "revoke", mid)
    assert first.returncode == 0 and first.stdout.strip() == f"revoked {mid}"
    audit = home / "audit.jsonl"
    missions = home / "missions.json"
    before = audit.read_bytes(), missions.read_bytes()

    second = cli(home, "mission", "revoke", mid)
    assert second.returncode == 0
    entries = [json.loads(line)["body"] for line in audit.read_text(encoding="utf-8").splitlines()]
    assert sum(e["type"] == "MISSION_REVOKED" and e["mission_id"] == mid for e in entries) == 1
    assert second.stdout.strip() == f"already revoked {mid}"
    assert (audit.read_bytes(), missions.read_bytes()) == before
    assert c.tool("verify_audit_log")["ok"] is True
    assert json.loads(cli(home, "mission", "inspect", mid).stdout)["status"] == "REVOKED"


@pytest.mark.parametrize("command", [
    ("mission", "revoke"), ("mission", "inspect"), ("orders", "--mission"), ("audit", "log", "--mission"),
])
def test_cli_unknown_mission_reports_to_stderr(tmp_path, command):
    result = cli(tmp_path, *command, "m_fake")
    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr.strip() == "unknown mission m_fake"


@pytest.mark.parametrize("command", [["audit", "verify"], ["audit", "log"]])
def test_cli_audit_folder_reports_path_without_traceback(setup, command):
    c, mid, home = setup
    c.close()
    audit = home / "audit.jsonl"
    audit.unlink(missing_ok=True)
    audit.mkdir()
    result = cli(home, *command)
    assert result.returncode == 2
    assert "Traceback" not in result.stderr
    assert "audit.jsonl" in result.stderr
    assert audit.is_dir()


def test_cli_key_folder_reports_path_without_traceback(tmp_path):
    assert cli(tmp_path, "mission", "new", "--budget", "100", "--category", "books").returncode == 0
    key = tmp_path / "key"
    key.rename(tmp_path / "key.bak")
    key.mkdir()
    result = cli(tmp_path, "mission", "new", "--budget", "100", "--category", "books")
    assert result.returncode == 2
    assert "Traceback" not in result.stderr
    assert "key" in result.stderr
    assert key.is_dir()


def test_shop_prompt_discovery(tmp_path):
    c = Client(tmp_path)
    try:
        init = c.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                     "clientInfo": {"name": "pytest", "version": "0"}})["result"]
        assert init["capabilities"]["prompts"] == {}
        assert "tools" in init["capabilities"]
        prompt, = c.call("prompts/list")["result"]["prompts"]
        assert prompt["name"] == "shop-within-mission"
        assert {a["name"]: a.get("required", False) for a in prompt["arguments"]} == {
            "goal": False, "mission_id": False,
        }
        default = c.call("prompts/get", {"name": prompt["name"]})["result"]
        assert init["instructions"] in default["messages"][0]["content"]["text"]
    finally:
        c.close()


def test_shop_prompt_uses_mission_and_instructions(setup):
    from mcp_server.server import INSTRUCTIONS

    c, mid, _ = setup
    args = {"goal": "Find a notebook", "mission_id": mid}
    result = c.call("prompts/get", {"name": "shop-within-mission", "arguments": args})["result"]
    message, = result["messages"]
    assert message["role"] == "user"
    assert message["content"]["type"] == "text"
    text = message["content"]["text"]
    assert args["goal"] in text and mid in text and INSTRUCTIONS in text


def test_shop_prompt_rejects_invalid_requests(setup):
    c, _, _ = setup
    assert c.call("prompts/get", {"name": "nope"})["error"]["code"] == -32602
    for args in ([], {"goal": 42}, {"mission_id": None}, {"unknown": "value"}):
        params = {"name": "shop-within-mission", "arguments": args}
        assert c.call("prompts/get", params)["error"]["code"] == -32602
    assert c.call("ping")["result"] == {}


def test_shop_prompt_accepts_null_arguments(setup):
    c, _, _ = setup
    omitted = c.call("prompts/get", {"name": "shop-within-mission"})["result"]
    params = {"name": "shop-within-mission", "arguments": None}
    assert c.call("prompts/get", params)["result"] == omitted


def read_resource(c: Client, uri: str) -> dict:
    content, = c.call("resources/read", {"uri": uri})["result"]["contents"]
    assert content["uri"] == uri
    assert content["mimeType"] == "application/json"
    return json.loads(content["text"])


def test_resources_are_advertised_and_listed(setup):
    c, mid, _ = setup
    init = c.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": "pytest", "version": "0"}})["result"]
    assert init["capabilities"]["resources"] == {}
    resources = c.call("resources/list")["result"]["resources"]
    assert [r["uri"] for r in resources] == [
        "sellable://policy", "sellable://audit/summary", f"sellable://missions/{mid}",
    ]
    assert all(r["name"] and r["mimeType"] == "application/json" for r in resources)


def test_mission_resource_template_can_be_filled_and_read(setup):
    c, mid, _ = setup
    template, = c.call("resources/templates/list")["result"]["resourceTemplates"]
    assert template["uriTemplate"] == "sellable://missions/{mission_id}"
    assert template["name"] and template["title"] and template["description"]
    assert template["mimeType"] == "application/json"

    uri = template["uriTemplate"].replace("{mission_id}", mid)
    assert read_resource(c, uri)["mission_id"] == mid


def test_resources_return_the_same_data_as_the_tools(setup):
    c, mid, _ = setup
    assert read_resource(c, "sellable://policy") == c.tool("get_policy")
    assert read_resource(c, "sellable://audit/summary") == c.tool("verify_audit_log")
    # The minute can tick over between the two calls, so it is compared on its own.
    mission, (listed,) = read_resource(c, f"sellable://missions/{mid}"), c.tool("list_missions")["missions"]
    assert abs(mission.pop("expires_in_minutes") - listed.pop("expires_in_minutes")) <= 1
    assert mission == listed


def test_mission_revoked_between_list_and_read_shows_its_status(setup):
    c, mid, home = setup
    uri = c.call("resources/list")["result"]["resources"][-1]["uri"]
    assert read_resource(c, uri)["status"] == "active"
    assert cli(home, "mission", "revoke", mid).returncode == 0
    assert read_resource(c, uri)["status"] == "revoked"
    assert uri in [r["uri"] for r in c.call("resources/list")["result"]["resources"]]


def test_expired_mission_resource_shows_its_status(setup):
    c, mid, home = setup
    path = home / "missions.json"
    missions = json.loads(path.read_text(encoding="utf-8"))
    missions[mid]["expires_at"] = int(time.time()) - 1
    path.write_text(json.dumps(missions), encoding="utf-8")
    assert read_resource(c, f"sellable://missions/{mid}")["status"] == "expired"


@pytest.mark.parametrize("uri", [
    "sellable://nope", "sellable://missions/", "sellable://missions/m_nope", "sellable://key",
    "sellable://missions/../key", "file:///etc/passwd", "",
])
def test_unknown_resource_is_an_error_and_server_keeps_serving(setup, uri):
    c, _, _ = setup
    assert c.call("resources/read", {"uri": uri})["error"]["code"] == -32002
    assert c.call("ping")["result"] == {}


@pytest.mark.parametrize("params", [{}, {"uri": None}, {"uri": 42}, {"uri": ["sellable://policy"]}])
def test_resource_uri_must_be_a_string(setup, params):
    c, _, _ = setup
    assert c.call("resources/read", params)["error"]["code"] == -32602


def test_resources_never_show_the_signing_key_or_signature(setup):
    c, mid, home = setup
    signature = json.loads((home / "missions.json").read_text(encoding="utf-8"))[mid]["signature"]
    listing = c.call("resources/list")["result"]
    shown = json.dumps([listing, *(read_resource(c, r["uri"]) for r in listing["resources"])])
    assert (home / "key").read_bytes().hex() not in shown
    assert signature not in shown


def test_damaged_store_is_a_resource_error_not_a_crash(setup):
    c, mid, home = setup
    (home / "missions.json").write_text("{broken", encoding="utf-8")
    for method, params in (("resources/list", {}), ("resources/read", {"uri": f"sellable://missions/{mid}"})):
        error = c.call(method, params)["error"]
        assert error["code"] == -32603 and "missions.json" in error["message"]
    assert c.call("ping")["result"] == {}


def test_audit_chain_detects_tampering(setup):
    c, mid, home = setup
    ok = c.tool("propose_purchase", mission_id=mid, items=[{"sku": cheapest(c, "books"), "qty": 1}])
    c.tool("place_order", approval_id=ok["approval_id"])
    assert c.tool("verify_audit_log")["ok"] is True
    f = home / "audit.jsonl"
    lines = f.read_text(encoding="utf-8").splitlines()
    entry = json.loads(lines[1])
    entry["body"]["total_paise"] = 1
    lines[1] = json.dumps(entry)
    f.write_text("\n".join(lines) + "\n", encoding="utf-8")
    bad = c.tool("verify_audit_log")
    assert bad["ok"] is False and bad["first_bad_seq"] == 1


def test_every_tool_has_a_non_empty_title(setup):
    c, _, _ = setup
    tools = c.call("tools/list")["result"]["tools"]
    assert tools
    for tool in tools:
        title = tool.get("title")
        assert isinstance(title, str) and title.strip(), tool["name"]


def test_no_tool_accepts_price_or_payee(setup):
    c, _, _ = setup
    tools = c.call("tools/list")["result"]["tools"]
    for t in tools:
        props = json.dumps(t["inputSchema"]).lower()
        assert "price_paise" not in props and "payee" not in props and "amount" not in props, t["name"]
    assert not any(t["name"] in ("create_mission", "sign_mission", "set_budget") for t in tools)


def test_protocol_errors(setup):
    c, _, _ = setup
    assert c.call("tools/call", {"name": "nope", "arguments": {}})["error"]["code"] == -32602
    assert c.call("resources/subscribe")["error"]["code"] == -32601
    assert c.call("ping")["result"] == {}


def test_non_object_request_gets_an_error_and_server_keeps_serving(setup):
    c, _, _ = setup
    for line in ("[1, 2]", '"hi"', "42", "null"):
        c.p.stdin.write(line + "\n")
        c.p.stdin.flush()
        assert json.loads(c.p.stdout.readline())["error"]["code"] == -32600
    assert c.call("ping")["result"] == {}


def test_non_object_params_and_non_string_tool_name_are_refused(setup):
    c, _, _ = setup
    for request in (
        {"jsonrpc": "2.0", "id": 101, "method": "initialize", "params": [1]},
        {"jsonrpc": "2.0", "id": 102, "method": "tools/call", "params": {"name": ["x"]}},
    ):
        c.p.stdin.write(json.dumps(request) + "\n")
        c.p.stdin.flush()
        assert json.loads(c.p.stdout.readline())["error"]["code"] == -32602
    assert c.call("ping")["result"] == {}


@pytest.mark.parametrize(("module", "program"), [
    ("merchant", "sellable-merchant"),
    ("replay", "sellable-replay"),
])
def test_other_cli_version_flags(tmp_path, module, program):
    from mcp_server.server import SERVER_INFO

    home = tmp_path / "unused"
    env = {**os.environ, "SELLABLE_HOME": str(home), "PYTHONPATH": str(ROOT)}
    env.pop("SELLABLE_AGENT_TOKEN", None)
    env.pop("SELLABLE_REVIEW_TOKEN", None)
    result = subprocess.run(
        [sys.executable, "-m", f"mcp_server.{module}", "--version"],
        cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [f"{program} {SERVER_INFO['version']}"]
    assert result.stderr == ""
    assert not home.exists()


def test_version_flag_matches_server_info(tmp_path):
    r = cli(tmp_path, "--version")
    assert r.returncode == 0, r.stderr

    c = Client(tmp_path)
    try:
        init = c.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                     "clientInfo": {"name": "pytest", "version": "0"}})
        version = init["result"]["serverInfo"]["version"]
    finally:
        c.close()

    assert r.stdout.strip() == f"sellable-mcp {version}"


def test_package_entrypoint_help(tmp_path):
    env = {**os.environ, "SELLABLE_HOME": str(tmp_path), "PYTHONPATH": str(ROOT)}
    result = subprocess.run(
        [sys.executable, "-m", "mcp_server", "--help"],
        cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert "usage: sellable-mcp" in result.stdout


def test_help_lists_how_to_start_the_server(tmp_path):
    # `serve` is handled before argparse, so the help text is the only place a new user learns it.
    r = cli(tmp_path, "--help")
    assert r.returncode == 0, r.stderr
    assert "serve --http --sandbox" in r.stdout
    assert "sellable-mcp demo" in r.stdout
    assert "mission new" in r.stdout


def test_cli_help_describes_commands_and_arguments(tmp_path, monkeypatch):
    # Keep option names and descriptions on a single line where possible.
    monkeypatch.setenv("COLUMNS", "160")
    commands = {
        "": ["mission", "catalog", "orders", "audit", "config", "demo", "--version"],
        "mission": ["new", "list", "revoke", "inspect"],
        "mission new": ["--budget", "--max-item-price", "--category", "--forbid", "--hours", "--intent"],
        "mission list": ["--status"],
        "mission revoke": ["mission_id"],
        "mission inspect": ["mission_id"],
        "catalog": ["search", "get"],
        "catalog search": ["--query", "--category", "--max-price", "--limit"],
        "catalog get": ["sku"],
        "orders": ["--mission", "get"],
        "orders get": ["order_id"],
        "audit": ["verify", "log"],
        "audit verify": [],
        "audit log": ["--limit", "--mission"],
        "config": ["--client"],
        "demo": [],
    }
    for command, entries in commands.items():
        result = cli(tmp_path, *command.split(), "--help")
        assert result.returncode == 0, result.stderr
        # The paragraph after the usage block describes this command.
        description = result.stdout.split("\n\n")[1]
        assert description and not description.endswith(":"), command
        lines = result.stdout.splitlines()
        for entry in entries:
            index = next((i for i, line in enumerate(lines) if line.split()[:1] == [entry]), None)
            assert index is not None, (command, entry)
            # argparse puts descriptions of wide choices (e.g. --client) on the next line.
            line = lines[index].strip()
            inline = "  " in line
            wrapped = index + 1 < len(lines) and lines[index + 1].startswith(" " * 12)
            assert inline or wrapped, (command, entry)


def test_version_output_is_single_line_on_stdout(tmp_path):
    r = cli(tmp_path, "--version")
    assert r.returncode == 0
    assert r.stdout.strip().count("\n") == 0
    assert r.stderr == ""


def test_version_flag_does_not_break_existing_subcommands(tmp_path):
    r = cli(tmp_path, "mission", "new", "--budget", "500", "--category", "books")
    assert r.returncode == 0, r.stderr
    mission_id = json.loads(r.stdout)["mission_id"]

    r = cli(tmp_path, "mission", "list")
    assert r.returncode == 0, r.stderr
    assert any(mission["mission_id"] == mission_id for mission in json.loads(r.stdout)["missions"])


def test_missing_subcommand_action_still_errors(tmp_path):
    assert cli(tmp_path, "mission").returncode == 2


def test_unknown_flag_still_rejected(tmp_path):
    assert cli(tmp_path, "--definitely-not-a-flag").returncode == 2


def test_cli_catalog_search_and_get(tmp_path):
    r = cli(tmp_path, "catalog", "search", "--category", "books", "--limit", "2")
    assert r.returncode == 0, r.stderr
    res = json.loads(r.stdout)["results"]
    assert len(res) == 2 and all(p["category"] == "books" for p in res)
    got = cli(tmp_path, "catalog", "get", res[0]["sku"])
    assert got.returncode == 0 and json.loads(got.stdout)["sku"] == res[0]["sku"]
    bad = cli(tmp_path, "catalog", "get", "NOPE-1")
    assert bad.returncode == 1 and "unknown sku" in json.loads(bad.stdout)["error"]
@pytest.mark.parametrize("query", ["book", "notebook pen"])
def test_cli_catalog_search_positional_matches_flag(tmp_path, query):
    flagged = cli(tmp_path, "catalog", "search", "--query", query)
    positional = cli(tmp_path, "catalog", "search", query)

    assert flagged.returncode == 0, flagged.stderr
    assert positional.returncode == 0, positional.stderr
    assert json.loads(positional.stdout) == json.loads(flagged.stdout)


def test_cli_catalog_search_rejects_both_query_forms(tmp_path):
    result = cli(tmp_path, "catalog", "search", "book", "--query", "pen")

    assert result.returncode == 2
    assert "use either the positional query or --query" in result.stderr

@pytest.mark.parametrize("sku", ["", "   "])
def test_cli_catalog_get_requires_nonblank_sku(tmp_path, sku):
    result = cli(tmp_path, "catalog", "get", sku)
    assert result.returncode == 1
    assert json.loads(result.stdout) == {"error": "sku is required"}


def test_cli_catalog_get_accepts_padded_lowercase_sku(tmp_path):
    search = cli(tmp_path, "catalog", "search", "--category", "books", "--limit", "1")
    assert search.returncode == 0, search.stderr
    sku = json.loads(search.stdout)["results"][0]["sku"]
    result = cli(tmp_path, "catalog", "get", f" {sku.lower()} ")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["sku"] == sku


@pytest.mark.parametrize("limit", ["0", "-3", "26", "100"])
def test_cli_catalog_search_limit_out_of_range_refused(tmp_path, limit):
    r = cli(tmp_path, "catalog", "search", "--limit", limit)
    assert r.returncode == 2
    assert "--limit must be between 1 and 25" in r.stderr
    assert r.stdout == ""


@pytest.mark.parametrize("limit", ["1", "25"])
def test_cli_catalog_search_limit_in_range_still_works(tmp_path, limit):
    r = cli(tmp_path, "catalog", "search", "--limit", limit)
    assert r.returncode == 0, r.stderr
    assert 1 <= len(json.loads(r.stdout)["results"]) <= int(limit)


def test_cli_audit_log_negative_limit_refused(tmp_path):
    r = cli(tmp_path, "audit", "log", "--limit", "-1")
    assert r.returncode == 2
    assert "--limit must be 0 (all) or a positive number" in r.stderr
    assert r.stdout == ""


def test_cli_audit_log_zero_limit_means_all(setup):
    c, mid, home = setup
    rows = json.loads(cli(home, "audit", "log", "--limit", "0").stdout)
    assert [x["type"] for x in rows] == ["MISSION_SIGNED"]


def test_cli_mission_new_trims_category_names_and_rejects_trimmed_overlap(tmp_path):
    ok = cli(tmp_path, "mission", "new", "--budget", "1000",
             "--category", " books ", "--forbid", " Electronics ")
    assert ok.returncode == 0, ok.stderr
    mission = json.loads(ok.stdout)
    assert mission["allowed_categories"] == ["books"]
    assert mission["forbidden_categories"] == ["electronics"]

    overlap = cli(tmp_path, "mission", "new", "--budget", "1000",
                  "--category", " Books ", "--forbid", "books")
    assert overlap.returncode == 2
    assert "books is both allowed and forbidden" in overlap.stderr


def test_cli_mission_ids_ignore_surrounding_spaces(setup):
    c, mid, home = setup
    padded = f"  {mid} \t"
    shown = json.loads(cli(home, "mission", "inspect", padded).stdout)
    assert shown["mission_id"] == mid and shown["status"] == "ACTIVE"
    assert shown == json.loads(cli(home, "mission", "inspect", mid).stdout)
    revoked = cli(home, "mission", "revoke", padded)
    assert revoked.returncode == 0, revoked.stderr
    assert revoked.stdout.strip() == f"revoked {mid}"
    assert json.loads(cli(home, "mission", "inspect", padded).stdout)["status"] == "REVOKED"
    unknown = cli(home, "mission", "inspect", "  m_fake  ")
    assert unknown.returncode == 1 and "unknown mission m_fake" in unknown.stderr
    assert "  m_fake" not in unknown.stderr
    assert unknown.stdout == ""


def test_cli_mission_inspect(setup):
    c, mid, home = setup
    sku = cheapest(c, "books")
    paid = c.tool("propose_purchase", mission_id=mid, items=[{"sku": sku, "qty": 1}])
    order = c.tool("place_order", approval_id=paid["approval_id"])
    pending = c.tool("propose_purchase", mission_id=mid, items=[{"sku": sku, "qty": 1}])
    r = cli(home, "mission", "inspect", mid)
    assert r.returncode == 0, r.stderr
    info = json.loads(r.stdout)
    price = order["amount_paise"]
    assert info["status"] == "ACTIVE" and info["budget_paise"] == 200000
    assert info["spent_paise"] == price and info["committed_paise"] == 2 * price
    assert info["remaining_paise"] == 200000 - 2 * price
    assert info["order_ids"] == [order["order_id"]]
    assert set(info["approval_ids"]) == {paid["approval_id"], pending["approval_id"]}
    assert cli(home, "mission", "revoke", mid).returncode == 0
    assert json.loads(cli(home, "mission", "inspect", mid).stdout)["status"] == "REVOKED"
    unknown = cli(home, "mission", "inspect", "m_fake")
    assert unknown.returncode == 1 and "unknown mission" in unknown.stderr
    assert unknown.stdout == ""


def test_cli_mission_blank_id_is_required(setup):
    c, mid, home = setup
    for action in ("inspect", "revoke"):
        for blank in ("", "   "):
            r = cli(home, "mission", action, blank)
            assert r.returncode == 2, (action, blank, r.stderr)
            assert "mission id is required" in r.stderr
            assert "unknown mission" not in r.stderr
            assert r.stdout == ""
    # Blank ids must not change state: the real mission is still active.
    assert json.loads(cli(home, "mission", "inspect", mid).stdout)["status"] == "ACTIVE"


def test_cli_audit_log(setup):
    c, mid, home = setup
    ok = c.tool("propose_purchase", mission_id=mid, items=[{"sku": cheapest(c, "books"), "qty": 1}])
    order = c.tool("place_order", approval_id=ok["approval_id"])
    r = cli(home, "audit", "log")
    assert r.returncode == 0, r.stderr
    rows = json.loads(r.stdout)
    assert [x["type"] for x in rows] == ["MISSION_SIGNED", "PROPOSAL", "ORDER"]
    assert rows[0]["actor"] == "user-cli" and rows[1]["status"] == "APPROVE"
    assert rows[2]["status"] == f"PAID {order['order_id']}" and rows[2]["mission_id"] == mid
    filtered = cli(home, "audit", "log", "--mission", mid)
    assert filtered.returncode == 0, filtered.stderr
    assert json.loads(filtered.stdout) == [row for row in rows if row["mission_id"] == mid]
    last = json.loads(cli(home, "audit", "log", "--limit", "1").stdout)
    assert [x["type"] for x in last] == ["ORDER"]
    assert rows[0]["status"] == "SIGNED" and rows[0]["amount"] == "₹2,000.00"
    assert rows[1]["amount"] == rows[2]["amount"] == f"₹{order['amount_paise'] / 100:,.2f}"


def test_cli_audit_log_rejected_proposals_and_revoked_mission(setup):
    c, mid, home = setup
    sku = cheapest(c, "electronics")
    price = c.tool("get_product", sku=sku)["price_paise"]
    refused = c.tool("propose_purchase", mission_id=mid, items=[{"sku": sku, "qty": 1}])
    c.tool("propose_purchase", mission_id=mid, items=[{"sku": "NOPE-1", "qty": 1}])
    assert cli(home, "mission", "revoke", mid).returncode == 0
    _, out_of_scope, unknown, revoked = json.loads(cli(home, "audit", "log").stdout)
    assert out_of_scope["status"] == refused["rule_id"]
    assert out_of_scope["amount"] == f"₹{price / 100:,.2f}"
    assert unknown["status"] == "UNKNOWN_SKU" and "amount" not in unknown
    assert revoked["status"] == "REVOKED" and "amount" not in revoked


def test_audit_rows_leave_out_a_status_the_event_does_not_have():
    from mcp_server.cli import _audit_rows

    [row] = _audit_rows([{"body": {"type": "SOMETHING_NEW", "seq": 0, "ts": 0}}], 0, None)
    assert row["status"] is None and "amount" not in row


@pytest.mark.parametrize("on_path", [True, False])
def test_config_uses_running_entry_point(tmp_path, monkeypatch, on_path):
    from mcp_server.cli import _client_config

    scripts = tmp_path / "with spaces"
    scripts.mkdir()
    executable = scripts / ("sellable-mcp.exe" if os.name == "nt" else "sellable-mcp")
    executable.touch(mode=0o755)
    monkeypatch.setenv("PATH", str(scripts) if on_path else "")
    monkeypatch.setattr(sys, "argv", [str(executable), "config"])
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SELLABLE_HOME", "missions")
    expected = {"command": str(executable), "args": [],
                "env": {"SELLABLE_HOME": str(tmp_path / "missions")}}
    assert _client_config("windsurf")["mcpServers"]["sellable"] == expected
    assert _client_config("vscode")["servers"]["sellable"] == {"type": "stdio", **expected}


def test_config_without_installed_entry_point(monkeypatch):
    import mcp_server.cli as cli_mod
    from mcp_server.cli import _client_config

    monkeypatch.setattr(sys, "argv", ["server.py", "config"])
    monkeypatch.setattr(cli_mod.shutil, "which", lambda name: "/usr/bin/uvx")
    monkeypatch.delenv("SELLABLE_HOME", raising=False)
    assert _client_config("claude")["mcpServers"]["sellable"] == {
        "command": "uvx", "args": ["sellable-mcp"]
    }


def test_cli_config_gemini_prints_mcp_servers_json(tmp_path):
    result = cli(tmp_path, "config", "--client", "gemini")
    assert result.returncode == 0, result.stderr
    server = json.loads(result.stdout)["mcpServers"]["sellable"]
    _assert_server_entry(server["command"], server["args"])
    assert "args" in server
    assert server["env"]["SELLABLE_HOME"] == str(tmp_path)


def test_cli_config_codex_prints_toml(tmp_path):
    result = cli(tmp_path, "config", "--client", "codex")
    assert result.returncode == 0, result.stderr
    assert "[mcp_servers.sellable]" in result.stdout
    _assert_printed_server_entry(result.stdout)
    assert "args = " in result.stdout
    assert "[mcp_servers.sellable.env]" in result.stdout
    assert f"SELLABLE_HOME = {json.dumps(str(tmp_path))}" in result.stdout


def test_cli_config_goose_prints_yaml(tmp_path):
    result = cli(tmp_path, "config", "--client", "goose")
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("extensions:")
    assert "name: sellable" in result.stdout
    _assert_printed_server_entry(result.stdout)
    assert "type: stdio" in result.stdout
    assert "enabled: true" in result.stdout
    assert f"SELLABLE_HOME: {json.dumps(str(tmp_path))}" in result.stdout


def _assert_server_entry(command, args):
    # The command name depends on how the CLI was started, so check the
    # whole entry: the installed script, uvx running it, or this Python
    # running the server module, as CI does.
    name = Path(command).name
    assert (
        (name in {"sellable-mcp", "sellable-mcp.exe"} and args == [])
        or (name in {"uvx", "uvx.exe"} and args == ["sellable-mcp"])
        or (command == sys.executable and args == ["-m", "mcp_server.server"])
    ), (command, args)


def _assert_printed_server_entry(text):
    # Codex prints TOML and Goose prints YAML, but both put the command
    # and args on their own lines as JSON values.
    lines = [line.strip() for line in text.splitlines()]
    command_line = next(
        line for line in lines if line.startswith(("command = ", "cmd: "))
    )
    args_line = next(
        line for line in lines if line.startswith(("args = ", "args: "))
    )
    separator = " = " if command_line.startswith("command") else ": "
    command = json.loads(command_line.split(separator, 1)[1])
    args = json.loads(args_line.split(separator, 1)[1])
    _assert_server_entry(command, args)


def test_cli_config_client(tmp_path):
    default = json.loads(cli(tmp_path, "config").stdout)
    assert set(default) == {"mcpServers"} and "sellable" in default["mcpServers"]
    assert json.loads(cli(tmp_path, "config", "--client", "cursor").stdout) == default
    vs = json.loads(cli(tmp_path, "config", "--client", "vscode").stdout)
    assert vs["servers"]["sellable"]["type"] == "stdio"
    assert cli(tmp_path, "config", "--client", "emacs").returncode == 2


@pytest.mark.parametrize("client", ["claude", "cursor", "vscode", "windsurf", "gemini", "codex", "goose", "zed", "cline"])
@pytest.mark.parametrize("spelling", [str.lower, str.upper, str.title])
def test_cli_config_client_accepts_any_letter_case(tmp_path, client, spelling):
    want = cli(tmp_path, "config", "--client", client)
    assert want.returncode == 0, want.stderr
    for given in (spelling(client), f"  {spelling(client)}  "):
        got = cli(tmp_path, "config", "--client", given)
        assert got.returncode == 0, got.stderr
        assert got.stdout == want.stdout
        assert got.stderr == want.stderr


def test_cli_config_client_still_refuses_an_unknown_name(tmp_path):
    result = cli(tmp_path, "config", "--client", "Emacs")
    assert result.returncode == 2
    assert result.stdout == ""
    assert "invalid choice" in result.stderr
    assert "cursor" in result.stderr


@pytest.mark.parametrize(("client", "key"), [("zed", "context_servers"), ("cline", "mcpServers")])
def test_cli_config_zed_and_cline(tmp_path, client, key):
    server = json.loads(cli(tmp_path, "config").stdout)["mcpServers"]["sellable"]
    result = cli(tmp_path, "config", "--client", client)
    assert result.returncode == 0
    assert json.loads(result.stdout) == {key: {"sellable": server}}


def test_cline_installed_command_omits_empty_args(tmp_path, monkeypatch):
    from mcp_server.cli import _client_config

    entry = tmp_path / "sellable-mcp.exe"
    entry.touch()
    monkeypatch.setattr(sys, "argv", [str(entry)])
    monkeypatch.delenv("SELLABLE_HOME", raising=False)
    assert _client_config("cline") == {"mcpServers": {"sellable": {"command": str(entry)}}}
    assert _client_config("zed") == {"context_servers": {"sellable": {"command": str(entry), "args": []}}}


@pytest.mark.parametrize("home_name", ["with spaces", "owner's missions", "dollar $HOME"])
def test_cli_config_vscode_prints_matching_install_command(tmp_path, home_name):
    import shlex

    result = cli(tmp_path / home_name, "config", "--client", "vscode")
    assert result.returncode == 0, result.stderr
    config = json.loads(result.stdout)["servers"]["sellable"]
    command = shlex.split(result.stderr.strip())
    assert command[:2] == ["code", "--add-mcp"]
    assert len(command) == 3
    assert json.loads(command[2]) == {"name": "sellable", **config}


@pytest.mark.parametrize("args", [(), ("--client", "claude"), ("--client", "cursor"),
                                  ("--client", "windsurf")])
def test_cli_config_other_clients_keep_stderr_empty(tmp_path, args):
    result = cli(tmp_path, "config", *args)
    assert result.returncode == 0
    assert "sellable" in json.loads(result.stdout)["mcpServers"]
    assert result.stderr == ""


@pytest.mark.parametrize("client", [None, "cursor", "vscode"])
def test_cli_config_without_uv_points_at_this_python(monkeypatch, client):
    from mcp_server import cli as cli_mod
    monkeypatch.setattr(cli_mod.shutil, "which", lambda name: None)
    cfg = cli_mod._client_config(client)
    entry = (cfg.get("servers") or cfg["mcpServers"])["sellable"]
    assert entry["command"] == sys.executable
    assert entry["args"] == ["-m", "mcp_server.server"]


def test_cli_config_with_uv_uses_uvx(monkeypatch):
    from mcp_server import cli as cli_mod
    monkeypatch.setattr(cli_mod.shutil, "which", lambda name: "/usr/bin/uvx")
    monkeypatch.delenv("SELLABLE_HOME", raising=False)
    entry = cli_mod._client_config(None)["mcpServers"]["sellable"]
    assert entry == {"command": "uvx", "args": ["sellable-mcp"]}


@pytest.mark.parametrize("args, message", [
    (["--budget", "500", "--category", ""], "--category cannot be empty"),
    (["--budget", "500", "--category", "  "], "--category cannot be empty"),
    (["--budget", "500", "--category", "books", "--forbid", ""], "--forbid cannot be empty"),
    (["--budget", "500", "--category", "books", "--forbid", "  "], "--forbid cannot be empty"),
    (["--budget", "2000", "--category", "toyz"], "unknown category toyz"),
    (["--budget", "2000", "--category", "books", "--forbid", "electronic"],
     "unknown category electronic"),
    (["--budget", "1000", "--category", "books", "--forbid", "books"],
     "books is both allowed and forbidden"),
    (["--budget", "1000", "--category", "Books", "--forbid", "books"],
     "books is both allowed and forbidden"),
    (["--budget", "1000", "--category", "books", "--category", "stationery",
      "--forbid", "books", "--forbid", "stationery"],
     "books, stationery are both allowed and forbidden"),
    (["--budget", "-500", "--category", "books"], "--budget must be"),
    (["--budget", "0", "--category", "books"], "--budget must be"),
    (["--budget", "1e308", "--category", "books"], "--budget must be"),
    (["--budget", "100", "--category", "books", "--hours", "1e308"], "--hours must be"),
    (["--budget", "0.001", "--category", "books"], "--budget must be"),
    (["--budget", "nan", "--category", "books"], "--budget must be"),
    (["--budget", "inf", "--category", "books"], "--budget must be"),
    (["--budget", "100", "--category", "books", "--hours", "-5"], "--hours must be a positive number"),
    (["--budget", "100", "--category", "books", "--hours", "0"], "--hours must be a positive number"),
    (["--budget", "100", "--category", "books", "--hours", "nan"], "--hours must be a positive number"),
    (["--budget", "100", "--category", "books", "--hours", "inf"], "--hours must be a positive number"),
    (["--budget", "100", "--category", "books", "--hours", "0.0001"], "--hours must be at least 1 second"),
])
def test_cli_mission_new_refuses_unusable_missions(tmp_path, args, message):
    r = cli(tmp_path, "mission", "new", *args)
    assert "Traceback" not in r.stderr
    assert r.returncode == 2 and message in r.stderr
    assert not (tmp_path / "missions.json").exists()
    assert not (tmp_path / "audit.jsonl").exists()


@pytest.mark.parametrize("budget, paise", [
    ("2000", 200_000), ("2000.5", 200_050), ("2000.55", 200_055),
    ("₹2,000", 200_000), ("2,000", 200_000), ("1,00,000", 10_000_000),
    ("1000000000", 100_000_000_000),
])
def test_cli_mission_new_accepts_rupee_formatted_budget(tmp_path, budget, paise):
    r = cli(tmp_path, "mission", "new", "--budget", budget, "--category", "books")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["budget_paise"] == paise


@pytest.mark.parametrize(("budget", "paise", "expected_intent"), [
    ("999.99", 99_999, "Buy books items within ₹999.99"),
    ("1000", 100_000, "Buy books items within ₹1,000"),
])
def test_cli_mission_new_intent_matches_signed_budget(tmp_path, budget, paise, expected_intent):
    r = cli(tmp_path, "mission", "new", "--budget", budget, "--category", "books")
    assert r.returncode == 0, r.stderr
    mission = json.loads(r.stdout)
    assert mission["budget_paise"] == paise
    assert mission["intent"] == expected_intent


@pytest.mark.parametrize("budget", [
    "2,00", "0,500", "1,2", "₹-500", "abc",
    "2000.555", "2000.554", "1e3", "1E2", "0.001", "10_000", "9" * 27,
])
def test_cli_mission_new_refuses_malformed_budget(tmp_path, budget):
    r = cli(tmp_path, "mission", "new", "--budget", budget, "--category", "books")
    assert r.returncode == 2 and "Traceback" not in r.stderr
    assert "--budget must be an amount in rupees such as 2000 or" in r.stderr
    assert not (tmp_path / "missions.json").exists()
    assert not (tmp_path / "audit.jsonl").exists()


@pytest.mark.parametrize("cap, paise", [
    ("800", 80_000), ("₹800", 80_000), ("1,000", 100_000), ("800.55", 80_055),
])
def test_cli_mission_new_accepts_item_price_cap(tmp_path, cap, paise):
    r = cli(tmp_path, "mission", "new", "--budget", "2000", "--category", "books",
            "--max-item-price", cap)
    assert r.returncode == 0, r.stderr
    mission = json.loads(r.stdout)
    assert mission["max_item_price_paise"] == paise
    assert mission["budget_paise"] == 200_000


@pytest.mark.parametrize("cap, message", [
    ("0", "--max-item-price must be a positive number of rupees"),
    ("-5", "--max-item-price must be an amount in rupees"),
    ("800.555", "--max-item-price must be an amount in rupees"),
    ("1e3", "--max-item-price must be an amount in rupees"),
    ("abc", "--max-item-price must be an amount in rupees"),
])
def test_cli_mission_new_refuses_bad_item_price_cap(tmp_path, cap, message):
    r = cli(tmp_path, "mission", "new", "--budget", "2000", "--category", "books",
            "--max-item-price", cap)
    assert r.returncode == 2 and "Traceback" not in r.stderr
    assert message in r.stderr and "--budget must" not in r.stderr
    assert not any((tmp_path / name).exists() for name in ("key", "missions.json", "audit.jsonl"))


def test_cli_mission_new_without_item_price_cap_is_unchanged(tmp_path):
    r = cli(tmp_path, "mission", "new", "--budget", "2000", "--category", "books")
    assert r.returncode == 0, r.stderr
    mission = json.loads(r.stdout)
    assert list(mission) == ["mission_id", "intent", "budget_paise", "allowed_categories",
                             "forbidden_categories", "expires_at"]
    saved = json.loads((tmp_path / "missions.json").read_text(encoding="utf-8"))
    assert set(saved[mission["mission_id"]]) == {*mission, "upsell_cap", "signature", "revoked",
                                                 "created_at"}


def test_cli_mission_new_accepts_subhour_lifetime_of_at_least_one_second(tmp_path):
    before = time.time()
    r = cli(tmp_path, "mission", "new", "--budget", "100", "--category", "books", "--hours", "0.001")
    after = time.time()
    assert r.returncode == 0, r.stderr
    expires_at = json.loads(r.stdout)["expires_at"]
    assert int(before + 3.6) <= expires_at <= int(after + 3.6)


@pytest.mark.parametrize("damage", [b'{"body":', b'\xff', b'null'])
@pytest.mark.parametrize("index", [1, 2])
def test_damaged_audit_keeps_verified_prefix_and_blocks_writes(setup, damage, index):
    c, mid, home = setup
    proposal = {"mission_id": mid, "items": [{"sku": cheapest(c, "books"), "qty": 1}]}
    approval = c.tool("propose_purchase", **proposal)["approval_id"]
    log = home / "audit.jsonl"
    intact = json.loads(cli(home, "audit", "verify").stdout)
    assert intact["ok"] and intact["entries"] == 2
    lines = log.read_bytes().splitlines()
    lines.insert(index, damage)
    log.write_bytes(b"\n".join(lines))

    def snapshot():
        return {f.name: f.read_bytes() for f in home.iterdir() if f.is_file()}

    before = snapshot()
    result = cli(home, "audit", "verify")
    assert result.returncode == 2 and "Traceback" not in result.stderr
    report = json.loads(result.stdout)
    assert report == c.tool("verify_audit_log")
    assert not report["ok"] and report["first_bad_seq"] == index
    assert report["entries"] == len(lines) and f"line {index + 1}" in report["error"]
    result = cli(home, "audit", "log")
    assert result.returncode == 2 and report["error"] in result.stderr
    assert [row["seq"] for row in json.loads(result.stdout)] == list(range(index))
    for args in [("new", "--budget", "100", "--category", "books"), ("revoke", mid)]:
        result = cli(home, "mission", *args)
        assert result.returncode == 2 and len(result.stderr.splitlines()) == 1
        assert "audit.jsonl" in result.stderr and "sellable-mcp audit verify" in result.stderr
    for name, args in [("propose_purchase", proposal), ("place_order", {"approval_id": approval})]:
        result = c.call("tools/call", {"name": name, "arguments": args})["result"]
        assert result["isError"] and "sellable-mcp audit verify" in result["content"][0]["text"]
    assert snapshot() == before


@pytest.mark.parametrize("below", [(), ("shop",), ("shop", "data")])
@pytest.mark.parametrize("args", [
    ("mission", "list"),
    ("mission", "new", "--budget", "100", "--category", "books"),
    ("audit", "verify"),
    ("catalog", "search", "--query", "book"),
    ("config",),
])
def test_cli_explains_when_home_is_not_a_folder(tmp_path, args, below):
    blocker = tmp_path / "afile"
    blocker.write_bytes(b"keep me")
    home = blocker.joinpath(*below)

    result = cli(home, *args)

    assert result.returncode == 2 and result.stdout == ""
    assert result.stderr.splitlines() == [
        f"cannot use {home} as SELLABLE_HOME: {blocker} is not a folder"]
    assert blocker.read_bytes() == b"keep me"


def test_append_refuses_to_extend_a_damaged_log(tmp_path, monkeypatch):
    from mcp_server import store

    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    log = tmp_path / "audit.jsonl"
    log.write_bytes(b'{"broken":')
    with pytest.raises(store.AuditError, match="sellable-mcp audit verify"):
        store.append_audit({"type": "PROPOSAL"})
    assert log.read_bytes() == b'{"broken":'


def test_search_matches_whole_words_and_ranks_by_quality(setup):
    c, _, _ = setup

    for q in ("bat", "cricket bat"):
        top = c.tool("search_catalog", query=q, max_results=5)["results"]
        assert top and all("bat" in r["name"].lower() for r in top)
        assert all("airpods" not in r["name"].lower() for r in top)

    # "true" must not match boolean attribute values (anc: true, veg: true, etc.).
    true_hits = c.tool("search_catalog", query="true", max_results=25)["results"]
    for r in true_hits:
        full = c.tool("get_product", sku=r["sku"])
        text = f"{full['name']} {full.get('description', '')}".lower()
        assert "true" in text.split()

    # Pens rank ahead of USB drives whose family is "pen drive".
    pens = c.tool("search_catalog", query="pen", max_results=4)["results"]
    assert len(pens) == 4
    assert all("pen" in r["name"].lower() for r in pens)
    assert all("sandisk" not in r["name"].lower() for r in pens)


@pytest.mark.parametrize("plain,natural", [
    ("laptop", "the laptop"),
    ("laptop", "a laptop"),
    ("habits book", "book about habits"),
    ("laptops", "The LAPTOPS"),
    ("habits book", "a book on habits"),
])
def test_search_ignores_filler_words_in_mixed_queries(setup, plain, natural):
    c, _, _ = setup
    expected = c.tool("search_catalog", query=plain, max_results=25)
    assert expected["results"]
    assert c.tool("search_catalog", query=natural, max_results=25) == expected


@pytest.mark.parametrize("query", ["the", "a the"])
def test_search_keeps_filler_only_queries(setup, query):
    c, _, _ = setup
    result = c.tool("search_catalog", query=query, max_results=25)
    browse = c.tool("search_catalog", max_results=25)
    assert result["count"] < browse["count"]


@pytest.mark.parametrize("one,two", [
    ("powerbank", "power bank"), ("smartwatch", "smart watch"), ("earbuds", "ear buds"),
    ("backpack", "back pack"), ("headphones", "head phones"),
])
def test_search_finds_a_compound_written_as_one_word_or_two(setup, one, two):
    c, _, _ = setup
    joined, split = (
        [r["sku"] for r in c.tool("search_catalog", query=q, max_results=25)["results"]] for q in (one, two)
    )
    assert len(joined) >= 3
    assert joined == split
    # It also works next to other words.
    brand = c.tool("get_product", sku=joined[0])["name"].split()[0]
    for q in (f"{brand} {one}", f"{brand} {two}", f"{two} {brand}", f"a {two} for {brand}"):
        assert joined[0] in [r["sku"] for r in c.tool("search_catalog", query=q, max_results=25)["results"]], q


def test_search_joins_only_whole_neighbouring_words(monkeypatch):
    from mcp_server import server

    def product(name, **attributes):
        return {"name": name, "category": "x", "price_paise": 100, "rating": 4, "stock": 1, "attributes": attributes}

    catalog = {"A": product("Power Bank"), "B": product("Battery Pack"), "C": product("Bank of Power Tools"),
               "D": product("Speaker 1.5 m"), "E": product("Note Book Stand 15 cm")}
    monkeypatch.setattr(server, "_catalog", lambda: catalog)
    monkeypatch.setattr(server, "_product", lambda sku, p, **_: {"sku": sku})

    def skus(query):
        return sorted(r["sku"] for r in server.tool_search_catalog(query=query)["results"])

    assert skus("powerbank") == ["A"]
    assert skus("power bank") == ["A", "C"]  # two words may still stand apart, as before
    assert skus("bat") == skus("batterypackx") == skus("ower bank") == []
    assert skus("bankpower") == []  # a word was left out between them
    assert skus("15") == ["E"] and skus("1 5") == ["D"]  # 1.5 is not 15
    assert skus("notebook stand") == skus("note bookstand") == ["E"]


def test_search_catalog_is_fast_and_ignores_attribute_keys():
    from mcp_server.server import tool_search_catalog

    # Attribute key "battery_h" must not match "battery_h" or "bat".
    bat_skus = {r["sku"] for r in tool_search_catalog(query="bat", max_results=25)["results"]}
    assert "XEAR-006" not in bat_skus  # AirPods Pro
    assert "XHDPH-006" not in bat_skus  # Sony WH-1000XM5

    # Count CPU work, excluding time spent waiting for a busy machine.
    t0 = time.process_time()
    for q in ("bat", "cricket bat", "pen", "laptop", "true"):
        tool_search_catalog(query=q, max_results=8)
    elapsed_ms = (time.process_time() - t0) * 1000 / 5
    assert elapsed_ms < 50.0


def test_search_uses_the_catalog_in_place_now(monkeypatch):
    # merchant.py and replay.py swap server.CATALOG after import; search must not use stale words.
    import mcp_server.server as srv

    sku = next(iter(srv.CATALOG))
    monkeypatch.setattr(srv, "CATALOG", {sku: {"name": "Brass Teapot", "category": "kitchen",
                                               "price_paise": 50000, "description": "",
                                               "attributes": {}, "stock": 3}})
    monkeypatch.setattr(srv, "_sold_counts", lambda: srv.Counter())
    assert [r["sku"] for r in srv.tool_search_catalog("teapot")["results"]] == [sku]


def test_two_servers_sharing_a_home_cannot_spend_one_approval_twice(tmp_path):
    """Every MCP client starts its own server process, and they all share SELLABLE_HOME."""
    rounds = 8
    servers = [Client(tmp_path), Client(tmp_path)]
    try:
        for i in range(rounds):
            r = cli(tmp_path, "mission", "new", "--budget", "500", "--category", "books")
            approval = servers[0].tool("propose_purchase", mission_id=json.loads(r.stdout)["mission_id"],
                                       items=[{"sku": "XKIDS-001", "qty": 1}])
            request = json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {
                "name": "place_order", "arguments": {"approval_id": approval["approval_id"]}}})
            for s in servers:
                s.p.stdin.write(request + "\n")
                s.p.stdin.flush()
            replies = [json.loads(s.p.stdout.readline())["result"] for s in servers]
            assert sorted(x.get("structuredContent", x).get("status", str(x)) for x in replies) == [
                "PAID", "REFUSED"]
        assert len(json.loads(cli(tmp_path, "orders").stdout)) == rounds, "a paid order is missing"
        assert json.loads(cli(tmp_path, "audit", "verify").stdout)["ok"]
    finally:
        for s in servers:
            s.close()


def test_an_order_waits_while_another_process_holds_the_store(setup, monkeypatch):
    from mcp_server import store
    c, mid, home = setup
    ok = c.tool("propose_purchase", mission_id=mid, items=[{"sku": "XKIDS-001", "qty": 1}])
    monkeypatch.setenv("SELLABLE_HOME", str(home))
    with store.locked():
        c.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 99, "method": "tools/call", "params": {
            "name": "place_order", "arguments": {"approval_id": ok["approval_id"]}}}) + "\n")
        c.p.stdin.flush()
        time.sleep(0.5)
        assert store.orders() == {}
    assert json.loads(c.p.stdout.readline())["result"]["structuredContent"]["status"] == "PAID"


def test_cli_catalog_categories_matches_tool(tmp_path):
    from mcp_server.server import tool_list_categories

    result = cli(tmp_path, "catalog", "categories")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == tool_list_categories()

    help_result = cli(tmp_path, "catalog", "--help")
    assert help_result.returncode == 0
    assert "list categories and product counts" in help_result.stdout


@pytest.mark.parametrize("price, expected", [
    ("0", 0), ("500", 500), ("499.50", 499.50),
    ("1,299", 1299), ("\u20b91,299", 1299),
    ("\u20b91299", 1299), ("1,29,999", 129999),
])
def test_cli_catalog_price_matches_tool(tmp_path, price, expected):
    result = cli(tmp_path, "catalog", "search", "--max-price", price, "--limit", "3")
    assert result.returncode == 0, result.stderr
    client = Client(tmp_path)
    try:
        assert json.loads(result.stdout) == client.tool("search_catalog", max_price_inr=expected, max_results=3)
    finally:
        client.close()


@pytest.mark.parametrize("price", ["-1", "nan", "inf", "abc", "1,2", "0,500", "\u20b9-1"])
def test_cli_invalid_max_price(tmp_path, price):
    result = cli(tmp_path, "catalog", "search", "--max-price", price)
    assert result.returncode == 2 and "--max-price" in result.stderr
    assert "non-negative number of rupees" in result.stderr
    assert "invalid float value" not in result.stderr
    assert result.stdout == ""


def test_cli_orders_get(setup):
    c, mid, home = setup
    proposal = c.tool("propose_purchase", mission_id=mid, items=[{"sku": cheapest(c, "books"), "qty": 1}])
    order = c.tool("place_order", approval_id=proposal["approval_id"])
    oid = order["order_id"]
    result = cli(home, "orders", "get", oid)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == c.tool("get_order", order_id=oid)

    missing = cli(home, "orders", "get", "missing")
    assert missing.returncode == 1
    assert json.loads(missing.stdout) == {"error": "unknown order missing"}
    assert cli(home, "orders", "--mission", mid, "get", oid).returncode == 2

    for empty in ("", "   "):
        blank = cli(home, "orders", "get", empty)
        assert blank.returncode == 1
        assert json.loads(blank.stdout) == {"error": "order id is required"}


def test_cli_orders_by_mission_matches_tool(setup):
    client, mid, home = setup
    orders = {"a": {"mission_id": mid, "created_at": 3},
              "b": {"mission_id": "m_b", "created_at": 2},
              "c": {"mission_id": mid, "created_at": 1}}
    (home / "orders.json").write_text(json.dumps(orders), encoding="utf-8")
    assert json.loads(cli(home, "orders").stdout) == list(orders.values())
    result = cli(home, "orders", "--mission", mid)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == client.tool("list_orders", mission_id=mid)


def test_cli_known_mission_with_no_orders_or_events(setup):
    _, mid, home = setup
    (home / "audit.jsonl").unlink()  # Remove the signing event from this temporary store.
    for command, expected in [(("orders",), {"orders": []}), (("audit", "log"), [])]:
        result = cli(home, *command, "--mission", mid)
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) == expected


def test_cli_damaged_audit_takes_priority_over_unknown_mission(tmp_path):
    (tmp_path / "audit.jsonl").write_text("broken\n", encoding="utf-8")
    result = cli(tmp_path, "audit", "log", "--mission", "m_fake")
    assert result.returncode == 2
    assert "audit.jsonl" in result.stderr
    assert json.loads(result.stdout) == []


def test_cli_blank_mission_does_not_list_all_orders(tmp_path):
    result = cli(tmp_path, "orders", "--mission", "")
    assert result.returncode == 2 and "--mission" in result.stderr
    assert result.stdout == ""


def test_cli_max_price_includes_exact_price_with_other_filters(tmp_path):
    result = cli(tmp_path, "catalog", "search", "--query", "Kashmir Willow", "--category", "cricket",
                 "--limit", "1", "--max-price", "1499")
    assert result.returncode == 0, result.stderr
    client = Client(tmp_path)
    try:
        expected = client.tool("search_catalog", query="Kashmir Willow", category="cricket", max_results=1, max_price_inr=1499)
        assert expected["results"][0]["sku"] == "BAT-001"
        assert json.loads(result.stdout) == expected
    finally:
        client.close()


def test_cli_catalog_search_exits_nonzero_for_unknown_category_only(tmp_path):
    bad = cli(tmp_path, "catalog", "search", "--category", "toyz")
    assert bad.returncode == 1
    bad_data = json.loads(bad.stdout)
    assert bad_data["count"] == 0 and bad_data["results"] == []
    assert "valid_categories" in bad_data

    empty = cli(tmp_path, "catalog", "search", "--category", "books", "--query", "zzznonexistentitem")
    assert empty.returncode == 0
    empty_data = json.loads(empty.stdout)
    assert empty_data["count"] == 0 and empty_data["results"] == []
    assert "valid_categories" not in empty_data


def test_sellable_home_expands_tilde_in_store_and_client_config(tmp_path, monkeypatch):
    from mcp_server import cli as cli_mod
    from mcp_server import store as store_mod

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("SELLABLE_HOME", "~/shop")
    monkeypatch.chdir(tmp_path)

    expected = (tmp_path / "shop").absolute()
    assert store_mod.home().absolute() == expected
    assert not (tmp_path / "~").exists()
    cfg = cli_mod._client_config("cursor")
    assert cfg["mcpServers"]["sellable"]["env"]["SELLABLE_HOME"] == str(expected)


def test_cli_names_a_damaged_missions_file_and_leaves_it_alone(tmp_path):
    path = tmp_path / "missions.json"
    damaged = '{"m_still_open": '
    path.write_text(damaged, encoding="utf-8")
    result = cli(tmp_path, "mission", "list")
    assert result.returncode == 2
    assert str(path) in result.stderr
    assert "Traceback" not in result.stderr
    assert len(result.stderr.strip().splitlines()) == 1
    assert path.read_text(encoding="utf-8") == damaged


@pytest.mark.parametrize("filename,value", [
    (name, value)
    for name in ("missions.json", "orders.json", "approvals.json")
    for value in ([], "invalid", 123, True, None)
])
def test_cli_rejects_non_object_store_files(tmp_path, filename, value):
    assert cli(tmp_path, "mission", "new", "--budget", "100",
               "--category", "books").returncode == 0
    path = tmp_path / filename
    payload = json.dumps(value)
    path.write_text(payload, encoding="utf-8")
    command = ("orders",) if filename == "orders.json" else ("mission", "list")
    result = cli(tmp_path, *command)
    assert result.returncode == 2, result.stderr
    assert "Traceback" not in result.stderr
    assert result.stdout == ""
    assert len(result.stderr.strip().splitlines()) == 1
    assert str(path) in result.stderr
    assert "expected a JSON object" in result.stderr
    assert path.read_text(encoding="utf-8") == payload


@pytest.mark.parametrize("filename,value,command", [
    ("missions.json", {}, ("mission", "list")),
    ("orders.json", {}, ("orders",)),
    ("approvals.json", {}, ("mission", "list")),
])
def test_cli_accepts_json_object_store_files(tmp_path, filename, value, command):
    if filename == "approvals.json":
        assert cli(tmp_path, "mission", "new", "--budget", "100",
                   "--category", "books").returncode == 0
    (tmp_path / filename).write_text(json.dumps(value), encoding="utf-8")
    result = cli(tmp_path, *command)
    assert result.returncode == 0, result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize("command", [("mission", "list"), ("orders",)])
def test_cli_missing_store_files_still_work(tmp_path, command):
    result = cli(tmp_path, *command)
    assert result.returncode == 0, result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize("filename,command", [
    ("orders.json", ("orders",)),
    ("approvals.json", ("mission", "list")),
])
def test_cli_invalid_json_store_files_still_exit_2(tmp_path, filename, command):
    if filename == "approvals.json":
        assert cli(tmp_path, "mission", "new", "--budget", "100",
                   "--category", "books").returncode == 0
    path = tmp_path / filename
    payload = '{"broken":'
    path.write_text(payload, encoding="utf-8")
    result = cli(tmp_path, *command)
    assert result.returncode == 2, result.stderr
    assert "Traceback" not in result.stderr
    assert len(result.stderr.strip().splitlines()) == 1
    assert str(path) in result.stderr
    assert path.read_text(encoding="utf-8") == payload


@pytest.mark.parametrize("name,read", [
    ("missions.json", "missions"),
    ("orders.json", "orders"),
    ("approvals.json", "approvals"),
])
def test_merchant_database_reads_valid_objects(tmp_path, name, read):
    import sqlite3

    from mcp_server import store

    db = sqlite3.connect(tmp_path / "merchant.sqlite3")
    db.execute("CREATE TABLE records(kind TEXT,id TEXT,body TEXT,PRIMARY KEY(kind,id))")
    db.execute("INSERT INTO records VALUES(?,?,?)", (name, "m1", json.dumps({"ok": True})))
    token = store.database.set(db)
    try:
        assert getattr(store, read)() == {"m1": {"ok": True}}
    finally:
        store.database.reset(token)
        db.close()


def test_stdio_server_answers_parse_errors_and_keeps_going(tmp_path):
    env = {**os.environ, "SELLABLE_HOME": str(tmp_path), "PYTHONPATH": str(ROOT)}
    ping = b'{"jsonrpc":"2.0","id":9,"method":"ping"}\n'
    for bad in (b'{"a":"\xff"}\n', b'[' * 100000 + b']' * 100000 + b'\n',
                b'{"a":' + b'1' * 5000 + b'}\n'):
        result = subprocess.run([sys.executable, "-m", "mcp_server.server"], cwd=ROOT, env=env,
                                input=bad + ping, capture_output=True, timeout=30)
        assert result.returncode == 0, result.stderr
        replies = [json.loads(line) for line in result.stdout.decode("utf-8").splitlines()]
        assert replies[0] == {"jsonrpc": "2.0", "id": None,
                              "error": {"code": -32700, "message": "parse error"}}
        assert any(reply.get("id") == 9 and "result" in reply for reply in replies)


def test_cli_catalog_search_cursor_paginates_and_rejects_invalid(tmp_path):
    p1 = cli(tmp_path, "catalog", "search", "--query", "laptop", "--limit", "1")
    assert p1.returncode == 0, p1.stderr
    d1 = json.loads(p1.stdout)
    assert d1["next_cursor"] and len(d1["results"]) == 1

    p2 = cli(tmp_path, "catalog", "search", "--query", "laptop", "--limit", "1",
             "--cursor", d1["next_cursor"])
    assert p2.returncode == 0, p2.stderr
    d2 = json.loads(p2.stdout)
    assert len(d2["results"]) == 1
    assert d2["results"][0]["sku"] != d1["results"][0]["sku"]

    bad = cli(tmp_path, "catalog", "search", "--query", "laptop", "--limit", "1",
              "--cursor", "not-a-valid-cursor")
    assert bad.returncode == 1
    assert "error" in json.loads(bad.stdout)


def test_cli_mission_new_accepts_any_category_case(tmp_path):
    ok = cli(tmp_path, "mission", "new", "--budget", "1000",
             "--category", "Books", "--category", "BOOKS", "--forbid", "Electronics")
    assert ok.returncode == 0, ok.stderr
    mission = json.loads(ok.stdout)
    assert mission["allowed_categories"] == ["books"]
    assert mission["forbidden_categories"] == ["electronics"]
    assert "books" in mission["intent"]

    bad = cli(tmp_path, "mission", "new", "--budget", "1000", "--category", "NotACategory")
    assert bad.returncode == 2
    assert "unknown category NotACategory" in bad.stderr


@pytest.mark.parametrize("mission", ["", "   "])
def test_cli_audit_log_refuses_blank_mission_filter(tmp_path, mission):
    result = cli(tmp_path, "audit", "log", "--mission", mission)
    assert result.returncode == 2
    assert "--mission requires a non-empty mission ID" in result.stderr
    assert result.stdout == ""


def test_doctor_fresh_home_runs_and_reports_all_checks(tmp_path):
    r = cli(tmp_path, "doctor")
    assert r.returncode == 0, r.stderr
    assert "Traceback" not in r.stderr
    assert "SELLABLE MCP Doctor" in r.stdout
    assert "[PASS] Python version:" in r.stdout
    assert "[PASS] Package version:" in r.stdout
    assert f"[PASS] SELLABLE_HOME: {tmp_path}" in r.stdout
    assert "[PASS] SELLABLE_HOME is writable" in r.stdout
    assert "[PASS] Signing key: none yet" in r.stdout
    assert "[PASS] Active missions: 0" in r.stdout
    assert "[PASS] Audit verification passed" in r.stdout
    assert "Overall status: HEALTHY" in r.stdout
    assert not (tmp_path / "key").exists()


def test_doctor_reports_a_lost_signing_key(tmp_path):
    assert cli(tmp_path, "mission", "new", "--budget", "100", "--category", "books").returncode == 0
    (tmp_path / "key").unlink()
    r = cli(tmp_path, "doctor")
    assert r.returncode == 1, r.stderr
    assert "[FAIL] Signing key missing" in r.stdout
    assert "Overall status: UNHEALTHY" in r.stdout


def test_doctor_existing_signing_key_is_healthy(tmp_path):
    assert cli(tmp_path, "mission", "new", "--budget", "100", "--category", "books").returncode == 0
    r = cli(tmp_path, "doctor")
    assert r.returncode == 0, r.stderr
    assert "Traceback" not in r.stderr
    assert "[PASS] Signing key exists" in r.stdout
    assert "[PASS] Active missions: 1" in r.stdout
    assert "[PASS] Audit verification passed" in r.stdout
    assert "Overall status: HEALTHY" in r.stdout
    key_path = tmp_path / "key"
    assert key_path.exists(), r.stdout
    assert key_path.read_bytes().hex() not in r.stdout


def test_doctor_writable_home_reports_writable(tmp_path):
    r = cli(tmp_path, "doctor")
    assert "[PASS] SELLABLE_HOME is writable" in r.stdout


def test_doctor_preserves_existing_probe_sentinel_and_cleans_up(tmp_path):
    sentinel = tmp_path / ".doctor-write-probe"
    sentinel_bytes = b"pre-existing sentinel\n"
    sentinel.write_bytes(sentinel_bytes)

    for _ in range(2):
        r = cli(tmp_path, "doctor")
        assert r.returncode == 0, r.stderr
        assert "[PASS] SELLABLE_HOME is writable" in r.stdout
        assert sentinel.read_bytes() == sentinel_bytes
        assert list(tmp_path.glob(".doctor-write-probe-*")) == []


def test_doctor_cleans_up_probe_on_write_failure(tmp_path, monkeypatch, capsys):
    import tempfile

    from mcp_server import cli as cli_mod

    sentinel = tmp_path / ".doctor-write-probe"
    sentinel_bytes = b"pre-existing sentinel\n"
    sentinel.write_bytes(sentinel_bytes)
    real_named_temp = tempfile.NamedTemporaryFile
    created: list[Path] = []

    class _FailingTempFile:
        def __init__(self, *args, **kwargs):
            self._inner = real_named_temp(*args, **kwargs)
            self.name = self._inner.name
            created.append(Path(self.name))

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self._inner.close()

        def write(self, _data):
            raise OSError("simulated write failure")

    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    monkeypatch.setattr(cli_mod.tempfile, "NamedTemporaryFile", _FailingTempFile)

    rc = cli_mod._doctor()
    out = capsys.readouterr().out
    assert rc == 1
    assert "[FAIL] SELLABLE_HOME is not writable" in out
    assert "Overall status: UNHEALTHY" in out
    assert len(created) == 1
    assert not created[0].exists()
    assert sentinel.read_bytes() == sentinel_bytes
    assert list(tmp_path.glob(".doctor-write-probe-*")) == []


def test_doctor_unwritable_home_reports_failure(tmp_path):
    home_file = tmp_path / "notadir"
    home_file.write_text("x", encoding="utf-8")
    env = {**os.environ, "SELLABLE_HOME": str(home_file), "PYTHONPATH": str(ROOT)}
    r = subprocess.run([sys.executable, "-m", "mcp_server.server", "doctor"], cwd=ROOT, env=env,
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode != 0, r.stderr
    assert "Traceback" not in r.stderr
    assert "[FAIL] SELLABLE_HOME:" in r.stdout
    assert "[FAIL] SELLABLE_HOME is not writable" in r.stdout


def test_doctor_damaged_audit_log_reports_failure(tmp_path):
    cli(tmp_path, "mission", "new", "--budget", "100", "--category", "books")
    (tmp_path / "audit.jsonl").write_text("not-json-at-all\n", encoding="utf-8")
    r = cli(tmp_path, "doctor")
    assert r.returncode != 0, r.stderr
    assert "Traceback" not in r.stderr
    assert "[FAIL] Audit verification failed" in r.stdout
    assert "Overall status: UNHEALTHY" in r.stdout


def test_doctor_damaged_mission_store_reports_failure(tmp_path):
    (tmp_path / "missions.json").write_text("[]", encoding="utf-8")
    r = cli(tmp_path, "doctor")
    assert r.returncode != 0, r.stderr
    assert "Traceback" not in r.stderr
    assert "[FAIL] Active missions: store damaged or unreadable" in r.stdout
    assert "Overall status: UNHEALTHY" in r.stdout


def test_doctor_missing_mission_store_reports_zero(tmp_path):
    r = cli(tmp_path, "doctor")
    assert "[PASS] Active missions: 0" in r.stdout


def test_doctor_multiple_simultaneous_failures_reported(tmp_path):
    cli(tmp_path, "mission", "new", "--budget", "100", "--category", "books")
    (tmp_path / "missions.json").write_text("[]", encoding="utf-8")
    (tmp_path / "audit.jsonl").write_text("garbage\n", encoding="utf-8")
    r = cli(tmp_path, "doctor")
    assert r.returncode != 0, r.stderr
    assert "Traceback" not in r.stderr
    assert "[FAIL] Active missions: store damaged or unreadable" in r.stdout
    assert "[FAIL] Audit verification failed" in r.stdout
    assert "Overall status: UNHEALTHY" in r.stdout


@pytest.mark.parametrize("pad", [" {} ", "\t{}\t", "\n{}\n"])
def test_orders_get_ignores_spaces_around_the_id(setup, pad):
    c, mid, home = setup
    proposal = c.tool("propose_purchase", mission_id=mid, items=[{"sku": cheapest(c, "books"), "qty": 1}])
    order = c.tool("place_order", approval_id=proposal["approval_id"])
    oid = order["order_id"]

    exact = cli(home, "orders", "get", oid)
    assert exact.returncode == 0, exact.stderr
    padded = cli(home, "orders", "get", pad.format(oid))
    assert padded.returncode == 0, padded.stderr
    assert padded.stdout == exact.stdout

    missing = cli(home, "orders", "get", pad.format("missing"))
    assert missing.returncode == 1
    assert json.loads(missing.stdout) == {"error": "unknown order missing"}


def test_the_mission_filters_ignore_spaces_around_the_id(setup):
    c, mid, home = setup
    proposal = c.tool("propose_purchase", mission_id=mid, items=[{"sku": cheapest(c, "books"), "qty": 1}])
    order = c.tool("place_order", approval_id=proposal["approval_id"])

    exact = cli(home, "orders", "--mission", mid)
    assert exact.returncode == 0, exact.stderr
    assert json.loads(exact.stdout)
    for padded in (f" {mid} ", f"\t{mid}\n"):
        got = cli(home, "orders", "--mission", padded)
        assert got.returncode == 0, got.stderr
        assert got.stdout == exact.stdout

    exact_log = cli(home, "audit", "log", "--mission", mid)
    assert exact_log.returncode == 0, exact_log.stderr
    for padded in (f" {mid} ", f"\t{mid}\n"):
        got = cli(home, "audit", "log", "--mission", padded)
        assert got.returncode == 0, got.stderr
        assert got.stdout == exact_log.stdout

    unknown = cli(home, "audit", "log", "--mission", " m_missing ")
    assert unknown.returncode == 1
    assert unknown.stderr.strip() == "unknown mission m_missing"
    assert order["order_id"] in exact_log.stdout


@pytest.mark.parametrize("blank", ["", "   ", "\t\n"])
def test_a_blank_id_is_still_refused(tmp_path, blank):
    assert json.loads(cli(tmp_path, "orders", "get", blank).stdout) == {"error": "order id is required"}
    assert cli(tmp_path, "orders", "--mission", blank).returncode == 2
    assert cli(tmp_path, "audit", "log", "--mission", blank).returncode == 2


# A copied id brings whatever space the source used: a web page hands over a
# non-breaking space, a document often a figure space. `str.strip()` removes
# every character Python calls whitespace, and these tests pin that for the
# three commands whose ids it now trims.
INVISIBLE_SPACES = ["\u00a0", "\u2007", "\u202f"]


@pytest.mark.parametrize("space", INVISIBLE_SPACES)
def test_orders_get_ignores_invisible_spaces_around_the_id(setup, space):
    c, mid, home = setup
    proposal = c.tool("propose_purchase", mission_id=mid, items=[{"sku": cheapest(c, "books"), "qty": 1}])
    order = c.tool("place_order", approval_id=proposal["approval_id"])
    oid = order["order_id"]

    exact = cli(home, "orders", "get", oid)
    assert exact.returncode == 0, exact.stderr
    padded = cli(home, "orders", "get", f"{space}{oid}{space}")
    assert padded.returncode == 0, padded.stderr
    assert padded.stdout == exact.stdout


@pytest.mark.parametrize("space", INVISIBLE_SPACES)
def test_the_mission_filters_ignore_invisible_spaces_around_the_id(setup, space):
    c, mid, home = setup
    proposal = c.tool("propose_purchase", mission_id=mid, items=[{"sku": cheapest(c, "books"), "qty": 1}])
    c.tool("place_order", approval_id=proposal["approval_id"])

    for args in (("orders", "--mission"), ("audit", "log", "--mission")):
        exact = cli(home, *args, mid)
        assert exact.returncode == 0, exact.stderr
        assert exact.stdout.strip()
        padded = cli(home, *args, f"{space}{mid}{space}")
        assert padded.returncode == 0, padded.stderr
        assert padded.stdout == exact.stdout


def test_a_zero_width_space_is_not_whitespace_and_is_not_trimmed(setup):
    """A zero-width space is not whitespace, so it stays part of the id: that is the rule, not a bug."""
    c, mid, home = setup
    proposal = c.tool("propose_purchase", mission_id=mid, items=[{"sku": cheapest(c, "books"), "qty": 1}])
    order = c.tool("place_order", approval_id=proposal["approval_id"])

    result = cli(home, "orders", "get", f"\u200b{order['order_id']}\u200b")
    assert result.returncode == 1
    assert json.loads(result.stdout) == {"error": f"unknown order \u200b{order['order_id']}\u200b"}


def test_mcp_tools_ignore_spaces_around_ids(setup):
    c, mid, home = setup
    sku = cheapest(c, "books")

    proposal = c.tool("propose_purchase", mission_id=f"  {mid}\t", items=[{"sku": sku, "qty": 1}])
    assert proposal["decision"] == "APPROVE"
    aid = proposal["approval_id"]

    order = c.tool("place_order", approval_id=f" {aid}\n")
    assert order["status"] == "PAID"
    oid = order["order_id"]

    # Reusing the same approval (with or without spaces) stays refused.
    assert c.tool("place_order", approval_id=aid) == {
        "status": "REFUSED", "reason": "approval already used",
    }
    assert c.tool("place_order", approval_id=f" {aid} ") == {
        "status": "REFUSED", "reason": "approval already used",
    }

    fetched = c.tool("get_order", order_id=f"\u00a0{oid} ")
    assert fetched["order_id"] == oid
    assert fetched["status"] == "PAID"


@pytest.mark.parametrize("blank", ["", "   ", "\t\n"])
def test_mcp_tools_still_refuse_blank_and_unknown_ids(setup, blank):
    c, mid, _ = setup
    sku = cheapest(c, "books")

    bad_prop = c.tool("propose_purchase", mission_id=blank, items=[{"sku": sku, "qty": 1}])
    assert bad_prop == {
        "decision": "REJECT", "rule_id": "INVALID_BASKET", "reason": "mission_id must not be blank.",
    }
    assert c.tool("place_order", approval_id=blank) == {
        "status": "REFUSED", "reason": "unknown approval_id",
    }
    assert c.tool("get_order", order_id=blank) == {"error": "order_id must not be blank."}

    unknown_prop = c.tool("propose_purchase", mission_id=" m_missing ", items=[{"sku": sku, "qty": 1}])
    assert unknown_prop["decision"] == "REJECT"
    assert unknown_prop["rule_id"] == "UNKNOWN_MISSION"
    assert unknown_prop["reason"] == "no signed mission m_missing"
    assert c.tool("place_order", approval_id=" apv_missing ") == {
        "status": "REFUSED", "reason": "unknown approval_id",
    }
    assert c.tool("get_order", order_id=" ord_missing ") == {"error": "unknown order ord_missing"}


def test_place_order_with_spaces_keeps_denied_or_expired_approval_refused(setup):
    c, mid, home = setup
    sku = cheapest(c, "books")
    proposal = c.tool("propose_purchase", mission_id=mid, items=[{"sku": sku, "qty": 1}])
    aid = proposal["approval_id"]

    # Expire the approval in the store, then call place_order with padded id.
    approvals_file = home / "approvals.json"
    approvals = json.loads(approvals_file.read_text(encoding="utf-8"))
    approvals[aid]["expires_at"] = 0
    approvals_file.write_text(json.dumps(approvals), encoding="utf-8")

    assert c.tool("place_order", approval_id=f" {aid} ") == {
        "status": "REFUSED", "reason": "approval expired; propose again",
    }


def test_search_matches_hyphenated_compounds_without_hyphens(setup, monkeypatch):
    import mcp_server.server as srv

    c, _, _ = setup
    hyphenated = [r["sku"] for r in c.tool("search_catalog", query="t-shirt", max_results=25)["results"]]
    assert hyphenated
    for q in ("T shirt", "tshirt", "tshirts"):
        assert [r["sku"] for r in c.tool("search_catalog", query=q, max_results=25)["results"]] == hyphenated

    # Any hyphenated catalog name is searchable with the hyphen omitted, not just t-shirt.
    for joined_q, spaced_q in (("fullzip", "full-zip"), ("drifit", "dri-fit"), ("dataintensive", "data-intensive")):
        expected = [r["sku"] for r in c.tool("search_catalog", query=spaced_q, max_results=25)["results"]]
        got = [r["sku"] for r in c.tool("search_catalog", query=joined_q, max_results=25)["results"]]
        assert expected and expected == got

    # Verify generality on 2-part and 3-part hyphenated names without changing ranking order.
    for q in ("cricket bat", "notebook", "shoes"):
        assert c.tool("search_catalog", query=q, max_results=25)["results"]

    monkeypatch.setattr(srv, "CATALOG", {
        "MUG-1": {"name": "Stainless-Steel Travel Mug", "category": "kitchen",
                  "price_paise": 49900, "description": "", "attributes": {}, "stock": 5},
        "TOY-1": {"name": "Out-of-Box Kit", "category": "toys",
                  "price_paise": 59900, "description": "", "attributes": {}, "stock": 5},
    })
    monkeypatch.setattr(srv, "_sold_counts", lambda: srv.Counter())
    assert [r["sku"] for r in srv.tool_search_catalog("stainlesssteel")["results"]] == ["MUG-1"]
    assert [r["sku"] for r in srv.tool_search_catalog("outofbox")["results"]] == ["TOY-1"]


@pytest.mark.parametrize("budget,hours,limit", [
    ("1000000001", "24", "--budget must be between 1 and 1000000000 INR"),
    ("1000000000.01", "24", "--budget must be between 1 and 1000000000 INR"),
    ("100", "721", "--hours must be between 1 and 720"),
    ("100", "720.001", "--hours must be between 1 and 720"),
    ("9" * 26 + ".99", "24", "--budget must be between 1 and 1000000000 INR"),
])
def test_cli_mission_new_refuses_excessive_bounds(tmp_path, budget, hours, limit):
    r = cli(tmp_path, "mission", "new", "--budget", budget, "--hours", hours,
            "--category", "books")
    assert r.returncode == 2 and limit in r.stderr, r.stderr
    assert "Traceback" not in r.stderr
    assert not any((tmp_path / name).exists() for name in ("key", "missions.json", "audit.jsonl"))


def test_cli_mission_new_accepts_both_maximum_bounds(tmp_path):
    before = time.time()
    r = cli(tmp_path, "mission", "new", "--budget", "₹1,00,00,00,000",
            "--hours", "720", "--category", "books", "--confirm-over", "1000000001",
            "--max-item-price", "1000000001")
    after = time.time()
    assert r.returncode == 0, r.stderr
    mission = json.loads(r.stdout)
    assert mission["budget_paise"] == 100_000_000_000
    assert int(before + 720 * 3600) <= mission["expires_at"] <= int(after + 720 * 3600)
    assert mission["confirm_over_paise"] == 100_000_000_100
    assert mission["max_item_price_paise"] == 100_000_000_100


def _call_mcp(name, arguments=None, req_id=1) -> dict:
    from mcp_server.server import handle_message

    raw = handle_message(
        {"jsonrpc": "2.0", "id": req_id, "method": "tools/call",
         "params": {"name": name, "arguments": arguments}}
    )
    assert raw is not None
    return json.loads(raw)


@pytest.mark.parametrize(("name", "arguments"), [
    ("search_catalog", {"extra": 1}),
    ("search_catalog", {"extra": None}),
    ("get_product", {"sku": "BOOK-001", "extra": None}),
    ("list_categories", {"unexpected": None}),
    ("list_missions", {"extra": 1}),
    ("list_approvals", {"mission_id": "m_1", "extra": 1}),
    ("place_order", {"approval_id": "apv_1", "extra": 1}),
    ("get_order", {"order_id": "ord_1", "extra": 1}),
    ("list_orders", {"extra": None}),
    ("get_policy", {"extra": 1}),
    ("verify_audit_log", {"extra": 1}),
])
def test_schema_rejects_unknown_fields_including_null(tmp_path, monkeypatch, name, arguments):
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    resp = _call_mcp(name, arguments)
    result = resp["result"]
    assert result["isError"] is True
    assert "unknown field" in result["content"][0]["text"]


@pytest.mark.parametrize(("name", "arguments", "expected"), [
    ("get_product", {}, "missing required field: sku"),
    ("get_product", None, "missing required field: sku"),
    ("place_order", {}, "missing required field: approval_id"),
    ("place_order", None, "missing required field: approval_id"),
    ("get_order", {}, "missing required field: order_id"),
    ("get_order", None, "missing required field: order_id"),
    ("get_product", {"sku": None}, "sku must be string"),
    ("list_approvals", {}, "missing required field: mission_id"),
    ("list_approvals", {"mission_id": None}, "mission_id must be string"),
    ("place_order", {"approval_id": None}, "approval_id must be string"),
    ("get_order", {"order_id": None}, "order_id must be string"),
])
def test_schema_rejects_missing_and_null_required_fields(tmp_path, monkeypatch, name, arguments, expected):
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    resp = _call_mcp(name, arguments)
    result = resp["result"]
    assert result["isError"] is True
    assert expected in result["content"][0]["text"]


def test_schema_omits_optional_nulls_and_uses_defaults(tmp_path, monkeypatch):
    from mcp_server.server import handle_message

    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    resp = _call_mcp(
        "search_catalog",
        {"query": None, "category": None, "max_price_inr": None, "cursor": None, "max_results": None},
    )
    result = resp["result"]
    assert result["isError"] is False
    assert len(result["structuredContent"]["results"]) == 8

    # Optional null on list_orders and omitted/None arguments -> {} also succeed.
    assert _call_mcp("list_orders", {"mission_id": None})["result"]["isError"] is False
    assert _call_mcp("list_categories", None)["result"]["isError"] is False
    omitted = json.loads(
        handle_message({"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "list_categories"}})
    )
    assert omitted["result"]["isError"] is False


@pytest.mark.parametrize("bad_args", [[1, 2], "bad", 123, True, False])
def test_schema_rejects_non_dict_arguments(tmp_path, monkeypatch, bad_args):
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    resp = _call_mcp("list_categories", bad_args)
    result = resp["result"]
    assert result["isError"] is True
    assert result["content"][0]["text"] == "arguments must be an object"


def test_schema_normalizes_integer_floats(tmp_path, monkeypatch):
    import mcp_server.server as srv

    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    captured = []
    orig = srv.TOOL_FUNCS["search_catalog"]

    def spy(**kwargs) -> dict:
        captured.append(kwargs)
        return orig(**kwargs)

    monkeypatch.setitem(srv.TOOL_FUNCS, "search_catalog", spy)

    res_int = _call_mcp("search_catalog", {"max_results": 5})["result"]
    assert res_int["isError"] is False
    assert len(res_int["structuredContent"]["results"]) == 5
    assert captured[-1] == {"max_results": 5}
    assert type(captured[-1]["max_results"]) is int

    res_float = _call_mcp("search_catalog", {"max_results": 5.0, "category": None})["result"]
    assert res_float["isError"] is False
    assert len(res_float["structuredContent"]["results"]) == 5
    assert captured[-1] == {"max_results": 5}
    assert type(captured[-1]["max_results"]) is int

@pytest.mark.parametrize(("name", "arguments", "fragment"), [
    ("search_catalog", {"max_results": True}, "integer"),
    ("search_catalog", {"max_results": False}, "integer"),
    ("search_catalog", {"max_price_inr": True}, "number"),
    ("search_catalog", {"max_results": "5"}, "integer"),
    ("search_catalog", {"max_price_inr": "100"}, "number"),
    ("search_catalog", {"max_results": 5.5}, "integer"),
    ("search_catalog", {"query": 123}, "string"),
    ("search_catalog", {"category": 123}, "string"),
    ("search_catalog", {"cursor": 123}, "string"),
    ("search_catalog", {"max_price_inr": float("nan")}, "finite"),
    ("search_catalog", {"max_price_inr": float("inf")}, "finite"),
    ("search_catalog", {"max_price_inr": float("-inf")}, "finite"),
    ("search_catalog", {"max_results": float("nan")}, "finite"),
    ("search_catalog", {"max_results": float("inf")}, "finite"),
    ("get_product", {"sku": 123}, "string"),
    ("place_order", {"approval_id": 123}, "string"),
    ("get_order", {"order_id": 123}, "string"),
    ("list_orders", {"mission_id": 123}, "string"),
])
def test_schema_rejects_invalid_types_and_non_finite_numbers(tmp_path, monkeypatch, name, arguments, fragment):
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    resp = _call_mcp(name, arguments)
    result = resp["result"]
    assert result["isError"] is True
    assert fragment in result["content"][0]["text"]


def test_schema_handles_huge_integers_without_overflow(tmp_path, monkeypatch):
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    resp = _call_mcp("search_catalog", {"max_price_inr": 10**400, "max_results": 25})
    result = resp["result"]
    assert result["isError"] is False
    assert len(result["structuredContent"]["results"]) == 25

    result = _call_mcp("search_catalog", {"max_results": 10**400})["result"]
    assert result["isError"]
    assert "max_results" in result["content"][0]["text"]


@pytest.mark.parametrize("bad_name", ["no_such_tool", 123, ["bad"], None])
def test_schema_preserves_jsonrpc_errors_for_unknown_and_non_string_tools(tmp_path, monkeypatch, bad_name):
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    resp = _call_mcp(bad_name, {})
    assert resp["error"]["code"] == -32602


@pytest.mark.parametrize(("arguments", "missing"), [
    (None, "mission_id"),
    ({}, "mission_id"),
    ({"items": [{"sku": "BOOK-001", "qty": 1}]}, "mission_id"),
    ({"mission_id": "m_1"}, "items"),
])
def test_schema_propose_purchase_rejects_missing_required_fields(tmp_path, monkeypatch, arguments, missing):
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    resp = _call_mcp("propose_purchase", arguments)
    result = resp["result"]
    assert result["isError"] is True
    assert result["content"][0]["text"] == f"missing required field: {missing}"


def test_schema_propose_purchase_rejects_non_dict_arguments(tmp_path, monkeypatch):
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    resp = _call_mcp("propose_purchase", ["not", "an", "object"])
    result = resp["result"]
    assert result["isError"] is True
    assert result["content"][0]["text"] == "arguments must be an object"


def test_schema_propose_purchase_allows_unknown_and_untyped_fields_past_schema(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))

    # Unknown top-level field bypasses schema validation; Python TypeError becomes generic internal error.
    resp_extra = _call_mcp(
        "propose_purchase",
        {"mission_id": "m_1", "items": [{"sku": "BOOK-001", "qty": 1}], "extra_secret_field": 1},
    )
    assert resp_extra["result"] == {"content": [{"type": "text", "text": "internal error"}], "isError": True}
    assert "structuredContent" not in resp_extra["result"]
    assert "extra_secret_field" not in json.dumps(resp_extra)
    assert "unexpected keyword" not in json.dumps(resp_extra)
    assert "TypeError" in capsys.readouterr().err

    # Non-schema types reach tool_propose_purchase() and keep INVALID_BASKET + audit behavior.
    for bad_args in (
        {"mission_id": "m_1", "items": [{"sku": "BOOK-001", "qty": 1}], "justification": 123},
        {"mission_id": 123, "items": [{"sku": "BOOK-001", "qty": 1}]},
        {"mission_id": "m_1", "items": []},
    ):
        resp = _call_mcp("propose_purchase", bad_args)
        sc = resp["result"]["structuredContent"]
        assert sc["decision"] == "REJECT"
        assert sc["rule_id"] == "INVALID_BASKET"

    audit_lines = (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(audit_lines) == 3
    assert all(json.loads(line)["body"]["rule_id"] == "INVALID_BASKET" for line in audit_lines)


def test_schema_validation_errors_set_observability_decision_and_omit_values(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    monkeypatch.setenv("SELLABLE_LOG_FORMAT", "json")
    monkeypatch.delenv("SELLABLE_OTEL", raising=False)

    cases = [
        ("list_categories", "secret-non-object-arg", "secret-non-object-arg"),
        ("get_product", {"sku": 987654321}, "987654321"),
        ("search_catalog", {"max_results": "secret-num-str"}, "secret-num-str"),
        ("propose_purchase", {"mission_id": "secret-mission-id"}, "secret-mission-id"),
    ]
    for name, arguments, secret_val in cases:
        resp = _call_mcp(name, arguments)
        result = resp["result"]
        assert result["isError"] is True
        assert secret_val not in result["content"][0]["text"]

    err_out = capsys.readouterr().err
    for _, _, secret_val in cases:
        assert secret_val not in err_out
    records = [json.loads(line) for line in err_out.splitlines() if line.strip()]
    assert [r["tool"] for r in records] == ["list_categories", "get_product", "search_catalog", "propose_purchase"]
    assert all(r["decision"] == "ERROR" for r in records)


def test_unexpected_typeerror_returns_generic_internal_error_and_logs_traceback(tmp_path, monkeypatch, capsys):
    import mcp_server.server as srv

    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    monkeypatch.setenv("SELLABLE_LOG_FORMAT", "json")
    monkeypatch.delenv("SELLABLE_OTEL", raising=False)

    def broken_tool() -> dict:
        raise TypeError("SENTINEL_UNEXPECTED_TYPEERROR")

    monkeypatch.setitem(srv.TOOL_FUNCS, "list_categories", broken_tool)
    resp = _call_mcp("list_categories", {})
    assert resp["result"] == {"content": [{"type": "text", "text": "internal error"}], "isError": True}
    assert "structuredContent" not in resp["result"]
    assert "SENTINEL_UNEXPECTED_TYPEERROR" not in json.dumps(resp)

    err_out = capsys.readouterr().err
    assert "Traceback (most recent call last):" in err_out
    assert "TypeError: SENTINEL_UNEXPECTED_TYPEERROR" in err_out
    records = [json.loads(line) for line in err_out.splitlines() if line.lstrip().startswith("{")]
    assert len(records) == 1 and records[0]["decision"] == "ERROR"


def test_store_and_audit_errors_preserve_messages(tmp_path, monkeypatch):
    import mcp_server.server as srv
    from mcp_server import store

    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))

    def raise_store() -> dict:
        raise store.StoreError("store file unreadable")

    def raise_audit() -> dict:
        raise store.AuditError("audit chain broken. Run sellable-mcp audit verify")

    monkeypatch.setitem(srv.TOOL_FUNCS, "list_categories", raise_store)
    res_store = _call_mcp("list_categories", {})["result"]
    assert res_store["isError"] is True
    assert "store file unreadable" in res_store["content"][0]["text"]

    monkeypatch.setitem(srv.TOOL_FUNCS, "list_categories", raise_audit)
    res_audit = _call_mcp("list_categories", {})["result"]
    assert res_audit["isError"] is True
    assert "sellable-mcp audit verify" in res_audit["content"][0]["text"]


def test_confirmation_flow_passes_cleaned_arguments_to_both_invocations(tmp_path, monkeypatch):
    import mcp_server.server as srv

    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    seen_calls = []

    def confirmable_tool(**kwargs) -> dict:
        seen_calls.append({**kwargs, "limit_type": type(kwargs["limit"])})
        conf = srv._confirmation.get()
        assert conf is not None
        if conf.shown is None:
            conf.shown = ("apv_1", 100, [("BOOK-001", 1)])
            conf.message = "Confirm?"
            return {"status": "REFUSED", "rule_id": "CONFIRM_PENDING"}
        return {"status": "PAID", "limit": kwargs["limit"]}

    monkeypatch.setitem(srv.TOOL_FUNCS, "confirm_tool", confirmable_tool)
    monkeypatch.setitem(
        srv._TOOL_SCHEMAS,
        "confirm_tool",
        {"type": "object", "properties": {"limit": {"type": "integer"}, "tag": {"type": "string"}}},
    )

    asked = []
    raw = srv.handle_message(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
         "params": {"name": "confirm_tool", "arguments": {"limit": 4.0, "tag": None}}},
        ask=lambda req_id, msg: asked.append((req_id, msg)) or "accept",
    )
    resp = json.loads(raw)
    assert resp["result"]["structuredContent"] == {"status": "PAID", "limit": 4}
    assert asked == [(1, "Confirm?")]
    assert seen_calls == [
        {"limit": 4, "limit_type": int},
        {"limit": 4, "limit_type": int},
    ]


def test_invalid_ids_through_tools_call(tmp_path):
    from mcp_server import store

    with store.use_home(tmp_path):
        before = store.approvals()
        for value in ("", "   ", "\t\n", 42):
            for tool, field in (("get_order", "order_id"), ("list_orders", "mission_id")):
                result = _call_mcp(tool, {field: value})["result"]
                assert result["isError"] is True
                assert field in result["content"][0]["text"]

            proposal = _call_mcp("propose_purchase", {
                "mission_id": value, "items": [{"sku": "BOOK-001", "qty": 1}],
            })["result"]["structuredContent"]
            assert proposal["decision"] == "REJECT"
            assert "mission_id" in proposal["reason"]
            assert store.approvals() == before

        unknown = _call_mcp("get_order", {"order_id": "ord_missing"})["result"]
        assert unknown["structuredContent"] == {"error": "unknown order ord_missing"}
        assert _call_mcp("list_orders", {})["result"]["structuredContent"] == {"orders": []}


@pytest.mark.parametrize("raw_id", ["m_nope", " m_nope ", "\tm_nope\n"])
def test_list_orders_rejects_unknown_mission_id(setup, raw_id):
    c, _, _ = setup
    resp = c.call("tools/call", {"name": "list_orders", "arguments": {"mission_id": raw_id}})
    result = resp["result"]
    assert result["isError"] is True
    assert result["structuredContent"] == {"error": "unknown mission m_nope"}


@pytest.mark.parametrize("pad", [" {} ", "\t{}\t", "\n{}\n", *[f"{s}{{}}{s}" for s in INVISIBLE_SPACES]])
def test_list_orders_ignores_spaces_around_valid_mission_id(setup, pad):
    c, mid, _ = setup
    proposal = c.tool("propose_purchase", mission_id=mid, items=[{"sku": cheapest(c, "books"), "qty": 1}])
    order = c.tool("place_order", approval_id=proposal["approval_id"])

    exact = c.call("tools/call", {"name": "list_orders", "arguments": {"mission_id": mid}})["result"]
    assert exact["isError"] is False
    assert [o["order_id"] for o in exact["structuredContent"]["orders"]] == [order["order_id"]]

    padded = c.call("tools/call", {"name": "list_orders", "arguments": {"mission_id": pad.format(mid)}})["result"]
    assert padded["isError"] is False
    assert padded["structuredContent"] == exact["structuredContent"]


def test_list_orders_does_not_trim_zero_width_space(setup):
    c, mid, _ = setup
    zw = f"\u200b{mid}\u200b"
    result = c.call("tools/call", {"name": "list_orders", "arguments": {"mission_id": zw}})["result"]
    assert result["isError"] is True
    assert result["structuredContent"] == {"error": f"unknown mission {zw}"}


def test_list_orders_known_empty_mission_and_omitted_mission(setup):
    c, mid, home = setup
    empty_res = c.call("tools/call", {"name": "list_orders", "arguments": {"mission_id": mid}})["result"]
    assert empty_res["isError"] is False
    assert empty_res["structuredContent"] == {"orders": []}

    proposal = c.tool("propose_purchase", mission_id=mid, items=[{"sku": cheapest(c, "books"), "qty": 1}])
    order = c.tool("place_order", approval_id=proposal["approval_id"])

    r2 = cli(home, "mission", "new", "--budget", "500", "--category", "books")
    assert r2.returncode == 0, r2.stderr
    mid2 = json.loads(r2.stdout)["mission_id"]

    still_empty = c.call("tools/call", {"name": "list_orders", "arguments": {"mission_id": mid2}})["result"]
    assert still_empty["isError"] is False
    assert still_empty["structuredContent"] == {"orders": []}

    all_orders = c.call("tools/call", {"name": "list_orders", "arguments": {}})["result"]
    assert all_orders["isError"] is False
    assert [o["order_id"] for o in all_orders["structuredContent"]["orders"]] == [order["order_id"]]


@pytest.mark.parametrize("damaged", [False, True])
def test_doctor_json_private_data(tmp_path, monkeypatch, damaged):
    import base64

    marker = "fictional-private-mission-text"
    credential = "fictional-private-api-credential"
    monkeypatch.setenv("APP_API_KEY", credential)
    assert cli(tmp_path, "mission", "new", "--budget", "100", "--category",
               "books", "--intent", marker).returncode == 0
    key = (tmp_path / "key").read_bytes()
    if damaged:
        (tmp_path / "audit.jsonl").write_text(marker + "\n", encoding="utf-8")
    text = cli(tmp_path, "doctor")
    result = cli(tmp_path, "doctor", "--json")
    assert result.returncode == text.returncode == int(damaged)
    data = json.loads(result.stdout)
    assert set(data) == {"healthy", "checks"}
    assert data["healthy"] is not damaged
    names = ["python_version", "package_version", "sellable_home", "home_writable",
             "signing_key", "active_missions", "audit_verification"]
    assert [check["name"] for check in data["checks"]] == names
    assert all(set(check) == {"name", "ok"} for check in data["checks"])
    expected = [line.startswith("[PASS]") for line in text.stdout.splitlines()
                if line.startswith(("[PASS]", "[FAIL]"))]
    assert [check["ok"] for check in data["checks"]] == expected
    assert all(type(check["ok"]) is bool for check in data["checks"])
    for secret in (marker, credential, key.hex(), base64.b64encode(key).decode()):
        assert secret not in result.stdout + result.stderr
    assert str(tmp_path) not in result.stdout
    assert not list(tmp_path.glob(".doctor-write-probe-*"))


def test_doctor_json_fresh_install(tmp_path):
    result = cli(tmp_path, "doctor", "--json")
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["healthy"] is True
    assert all(check["ok"] for check in data["checks"])
    assert not (tmp_path / "key").exists()


def test_cli_catalog_accepts_space_and_equals_forms(tmp_path):
    csv_file = tmp_path / "shop.csv"
    csv_file.write_text(
        "sku,name,category,price_paise,stock\nA1,Book,custom_books,1500,3\n",
        encoding="utf-8",
    )
    home = tmp_path / "home"
    spaced = cli(home, "--catalog", str(csv_file), "catalog", "categories")
    equals = cli(home, f"--catalog={csv_file}", "catalog", "categories")
    assert spaced.returncode == 0, spaced.stderr
    assert equals.returncode == 0, equals.stderr
    assert json.loads(spaced.stdout) == json.loads(equals.stdout)
    assert json.loads(equals.stdout)["categories"] == {"custom_books": 1}

    mission_equals = cli(
        home, "mission", "new", "--budget", "100", "--category", "custom_books",
        f"--catalog={csv_file}",
    )
    assert mission_equals.returncode == 0, mission_equals.stderr
    assert json.loads(mission_equals.stdout)["allowed_categories"] == ["custom_books"]

    missing_value = cli(home, "--catalog=")
    assert missing_value.returncode != 0
    assert "--catalog requires a CSV path" in missing_value.stderr


def test_cli_catalog_help_and_misplaced_flag_message(tmp_path):
    top_help = cli(tmp_path, "--help")
    mission_help = cli(tmp_path, "mission", "new", "--help")
    assert top_help.returncode == 0, top_help.stderr
    assert mission_help.returncode == 0, mission_help.stderr
    assert "--catalog FILE" in top_help.stdout
    assert "--catalog FILE" in mission_help.stdout

    for extra in (["--catalog", "shop.csv"], ["--catalog=shop.csv"]):
        misplaced = cli(tmp_path, "catalog", "categories", *extra)
        assert misplaced.returncode == 2
        assert "--catalog must go before the command" in misplaced.stderr
        assert "mission new" in misplaced.stderr
