"""
tests/gateway/test_r_order_value.py - R_ORDER_VALUE order value tests
"""
import time

from apps.api.gateway.rules import rule_order_value
from apps.api.gateway.types import Proposal, ProposalItem, Violation


# R_ORDER_VALUE: order value computed from upstream's own quote × quantity.
# Model-supplied price is ignored (same principle as server-side pricing).
def test_order_value_within_limit():
    """Order total within max_order_inr → no violation."""
    p = Proposal(mission_id="m1", items=(
        ProposalItem(sku="SKU-1", qty=1, price_paise=10000),
    ))
    # computed_total=10000 paise, max_order_inr=500 INR (=50000 paise) → within
    result = rule_order_value(10000, 50000, p, {"max_order_inr": 500})
    assert result is None


def test_order_value_exceeds_limit():
    """Order total exceeding max_order_inr → violation."""
    p = Proposal(mission_id="m1", items=(
        ProposalItem(sku="SKU-1", qty=1, price_paise=10000),
    ))
    # computed_total=10000 paise, max_order_inr=50 INR (=5000 paise) → exceeds
    result = rule_order_value(10000, 5000, p, {"max_order_inr": 50})
    assert isinstance(result, Violation)
    assert result.rule_id == "R_ORDER_VALUE"


def test_order_value_no_mandate():
    """No mandate → no check."""
    p = Proposal(mission_id="m1", items=(
        ProposalItem(sku="SKU-1", qty=1, price_paise=10000),
    ))
    result = rule_order_value(10000, 0, p, None)
    assert result is None


def test_order_value_zero_max():
    """max_order_inr=0 means no limit."""
    p = Proposal(mission_id="m1", items=(
        ProposalItem(sku="SKU-1", qty=1, price_paise=10000),
    ))
    result = rule_order_value(100000, 0, p, {"max_order_inr": 0})
    assert result is None
