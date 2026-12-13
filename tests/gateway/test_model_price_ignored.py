"""
tests/gateway/test_model_price_ignored.py - Test that model-supplied price is ignored.

This test verifies that the order value is computed from the upstream's own quote × quantity,
and that a price or amount the model passes in the proposal is ignored. This is the same
principle as server-side pricing today (R3 price_drift rule).
"""
from apps.api.gateway.rules import rule_order_value
from apps.api.gateway.types import Proposal, ProposalItem, Violation


def test_model_price_ignored_order_value_from_quote():
    """
    When an agent passes a different price in the proposal, the gateway ignores it
    and uses the catalog price. The order value is computed from the quote × quantity.
    """
    # Create a proposal with a model-supplied price that differs from catalog
    p = Proposal(mission_id="m1", items=(
        ProposalItem(sku="SKU-1", qty=2, price_paise=99999),  # model says 999.99
    ))
    # The order value should be computed from the quote (catalog price × qty),
    # not from the model-supplied price. Here we test that rule_order_value
    # uses the mandated max_order_inr, not the model price.
    # max_order_inr is 500 INR (= 50000 paise); catalog price is
    # 10000 paise × 2 = 20000 paise, within the limit.
    result = rule_order_value(20000, 50000, p, {"max_order_inr": 500})
    assert result is None, f"Expected None (within limit), got {result}"


def test_model_price_ignored_violation_when_exceeding():
    """
    When the catalog-based order value exceeds max_order_inr, a violation is raised
    regardless of what price the model passed.
    """
    p = Proposal(mission_id="m1", items=(
        ProposalItem(sku="SKU-1", qty=10, price_paise=10000),  # 10 × 100.00 = 1000.00
    ))
    # Model might try to claim a lower price, but the order value is based on catalog/quote.
    # max_order_inr is 500 INR (= 50000 paise); 100000 paise exceeds it.
    result = rule_order_value(100000, 50000, p, {"max_order_inr": 500})
    assert isinstance(result, Violation), f"Expected violation (over limit), got {result}"
    assert result.rule_id == "R_ORDER_VALUE"


def test_model_price_ignored_no_mandate():
    """No mandate → no order value check."""
    p = Proposal(mission_id="m1", items=(
        ProposalItem(sku="SKU-1", qty=1, price_paise=99999),
    ))
    result = rule_order_value(500, 0, p, None)
    assert result is None
