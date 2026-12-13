"""
tests/gateway/test_r_position_limit.py - R_POSITION_LIMIT position limit tests
"""
from apps.api.gateway.rules import rule_position_limit
from apps.api.gateway.types import Violation


def test_position_limit_within():
    """Position value within max_position_inr → no violation."""
    result = rule_position_limit(100, 500)
    assert result is None


def test_position_limit_exceeded():
    """Position value exceeding max_position_inr → violation."""
    result = rule_position_limit(600, 500)
    assert isinstance(result, Violation)
    assert result.rule_id == "R_POSITION_LIMIT"


def test_position_limit_no_limit():
    """max_position_inr=0 means no limit."""
    result = rule_position_limit(1000, 0)
    assert result is None


def test_position_limit_at_boundary():
    """Position value at exactly max_position_inr → no violation (fail-closed would reject,
    but this implementation uses > check)."""
    result = rule_position_limit(500, 500)
    # Current implementation uses > check, so at-boundary is allowed
    assert result is None, f"Expected None, got {result}"