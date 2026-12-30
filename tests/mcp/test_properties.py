"""An approved basket must fit the signed mission and its remaining budget (#123)."""

from tempfile import TemporaryDirectory

import pytest

from mcp_server import server, store

pytest.importorskip("hypothesis")

from hypothesis import event, given, settings
from hypothesis import strategies as st

CATALOG = server.CATALOG
SKUS = tuple(sorted(CATALOG))
CATEGORIES = sorted({p["category"] for p in CATALOG.values()})


@st.composite
def purchases(draw):
    size = draw(st.integers(1, 20))
    skus = draw(st.lists(st.sampled_from(SKUS), min_size=size, max_size=size, unique=True))
    # Mix unrestricted baskets with in-stock ones so stock checks don't mask policy errors.
    in_stock = draw(st.booleans())
    items = []
    for sku in skus:
        limit = min(50, CATALOG[sku]["stock"]) if in_stock else 50
        items.append({"sku": sku, "qty": draw(st.integers(1, max(1, limit)))})

    categories = {CATALOG[sku]["category"] for sku in skus}
    category = st.sampled_from(CATEGORIES)
    allowed = draw(st.sets(category, min_size=1))
    forbidden = draw(st.sets(category))
    if draw(st.booleans()):
        allowed = allowed | categories
        forbidden = forbidden - categories

    total = sum(CATALOG[line["sku"]]["price_paise"] * line["qty"] for line in items)
    spent = draw(st.integers(0, total))
    remaining = draw(st.one_of(st.sampled_from([total, total - 1]), st.integers(1, 2 * total)))
    return items, total, spent, spent + remaining, allowed, forbidden


@settings(max_examples=500)
@given(purchases())
def test_approval_respects_budget_and_scope(purchase):
    items, total, spent, budget, allowed, forbidden = purchase
    # A pytest fixture would be shared by all 500 examples, including R6 history.
    with TemporaryDirectory() as home, pytest.MonkeyPatch.context() as patch:
        patch.setenv("SELLABLE_HOME", home)
        mission = store.new_mission(
            intent="Buy catalog items",
            budget_paise=budget,
            hours=1,
            allowed=sorted(allowed),
            forbidden=sorted(forbidden),
        )
        mid = mission["mission_id"]
        if spent:
            # Seed prior spending without reducing the stock available to this basket.
            store.save_orders({"prior": {"mission_id": mid, "amount_paise": spent, "items": []}})

        before = store.approvals()
        result = server.tool_propose_purchase(mid, items)
        event(result["decision"])
        categories = {CATALOG[line["sku"]]["category"] for line in items}
        stocked = all(line["qty"] <= CATALOG[line["sku"]]["stock"] for line in items)
        in_scope = categories <= allowed and categories.isdisjoint(forbidden)
        if stocked and in_scope and total <= budget - spent:
            assert result["decision"] == "APPROVE", result

        if result["decision"] == "APPROVE":
            assert total <= budget - spent
            assert categories <= allowed
            assert categories.isdisjoint(forbidden)
            after = store.approvals()
            assert after.keys() - before.keys() == {result["approval_id"]}
            approval = after[result["approval_id"]]
            assert approval["mission_id"] == mid
            assert approval["used"] is False
            assert approval["amount_paise"] == total
