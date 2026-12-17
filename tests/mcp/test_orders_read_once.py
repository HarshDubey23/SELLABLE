"""Stock checks read orders.json once per tool call, not once per SKU or search result."""
from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from apps.api.products import CATALOG
from mcp_server import server, store


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    return tmp_path


@pytest.fixture
def orders_reads(monkeypatch: pytest.MonkeyPatch) -> Counter[str]:
    reads: Counter[str] = Counter()
    real_read = store._read

    def counting_read(name: str, default: Any) -> Any:
        reads[name] += 1
        return real_read(name, default)

    monkeypatch.setattr(store, "_read", counting_read)
    return reads


def _book_skus(n: int) -> list[str]:
    skus = sorted((s for s, p in CATALOG.items() if p["category"] == "books"),
                  key=lambda s: (CATALOG[s]["price_paise"], s))
    assert len(skus) >= n
    return skus[:n]


def _mission() -> str:
    return store.new_mission(intent="test", budget_paise=10_000_000, allowed=["books"],
                             forbidden=[], hours=1)["mission_id"]


def test_search_reads_orders_once_for_a_full_page(home: Path, orders_reads: Counter[str]):
    page = server.tool_search_catalog(max_results=25)
    assert len(page["results"]) == 25
    assert orders_reads["orders.json"] == 1


def test_search_stock_left_still_counts_every_order(home: Path):
    first, second = _book_skus(2)
    store.save_orders({
        "ord_a": {"mission_id": "m", "amount_paise": 1, "items": [{"sku": first, "qty": 2}]},
        "ord_b": {"mission_id": "m", "amount_paise": 1,
                  "items": [{"sku": first, "qty": 1}, {"sku": second, "qty": 3}]},
    })
    expected = {sku: max(0, int(CATALOG[sku].get("stock", 0)) - 3) for sku in (first, second)}
    for sku, left in expected.items():
        assert server.tool_get_product(sku)["stock_left"] == left
    # Searching for the SKU itself must report the same number as get_product.
    for sku, left in expected.items():
        hit = [r for r in server.tool_search_catalog(query=sku, max_results=25)["results"]
               if r["sku"] == sku]
        assert hit and hit[0]["stock_left"] == left


def _reads_for_basket(skus: list[str], reads: Counter[str]) -> int:
    mid = _mission()
    reads.clear()
    out = server.tool_propose_purchase(mid, [{"sku": s, "qty": 1} for s in skus])
    assert out["decision"] == "APPROVE", out
    propose_reads = reads["orders.json"]
    reads.clear()
    assert server.tool_place_order(out["approval_id"])["status"] == "PAID"
    return propose_reads * 1000 + reads["orders.json"]


def test_propose_and_place_order_reads_do_not_grow_with_basket_size(
        home: Path, orders_reads: Counter[str]):
    skus = _book_skus(3)
    one = _reads_for_basket(skus[:1], orders_reads)
    three = _reads_for_basket(skus, orders_reads)
    assert one == three
