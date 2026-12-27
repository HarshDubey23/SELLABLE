"""
tests/gateway/test_r_order_count.py - R_ORDER_COUNT order-count limit tests
"""
from apps.api.gateway.rules import rule_order_count
from apps.api.gateway.types import Violation


def test_order_count_within():
    """Orders within max_orders_per_day → no violation (with state)."""
    state = {"proposal_ts": {"m1": [1000, 2000, 3000]}}  # 3 proposals today
    result = rule_order_count(3, 5, "m1", state)
    assert result is None


def test_order_count_exceeded():
    """Orders exceeding max_orders_per_day → violation (with state)."""
    state = {"proposal_ts": {"m1": [1000, 2000, 3000, 4000, 5000, 6000]}}  # 6 proposals today
    result = rule_order_count(6, 5, "m1", state)
    assert isinstance(result, Violation)
    assert result.rule_id == "R_ORDER_COUNT"


def test_order_count_no_limit():
    """max_orders_per_day=0 means no limit."""
    state = {"proposal_ts": {"m1": [1000, 2000, 3000]}}
    result = rule_order_count(3, 0, "m1", state)
    assert result is None


def test_order_count_no_state():
    """No state → no check."""
    result = rule_order_count(3, 5, "m1", None)
    assert result is None


def test_order_count_exactly_at_max():
    """Exactly at max_orders_per_day → violation (fail-closed, uses >=)."""
    state = {"proposal_ts": {"m1": [1000, 2000, 3000, 4000, 5000]}}  # 5 proposals today
    result = rule_order_count(5, 5, "m1", state)
    # Current implementation uses >=, so 5 >= 5 triggers violation
    assert isinstance(result, Violation), f"Expected violation, got {result}"
