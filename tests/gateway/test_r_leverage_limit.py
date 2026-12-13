"""
tests/gateway/test_r_leverage_limit.py - R_LEVERAGE_LIMIT leverage limit tests
"""
from apps.api.gateway.rules import rule_leverage_limit
from apps.api.gateway.types import Violation


def test_leverage_limit_within():
    """Leverage within max_leverage → no violation."""
    result = rule_leverage_limit(0.5, 1.0)
    assert result is None


def test_leverage_limit_exceeded():
    """Leverage exceeding max_leverage → violation."""
    result = rule_leverage_limit(2.0, 1.0)
    assert isinstance(result, Violation)
    assert result.rule_id == "R_LEVERAGE_LIMIT"


def test_leverage_limit_no_limit():
    """When the field is present, max_leverage=1.0 is a real cap.

    (No limit at all is expressed by the cap being absent/None at the
    execution layer, e.g. a legacy mandate without the field — not by
    a numeric cap of 1.0.)
    """
    result = rule_leverage_limit(5.0, 1.0)
    assert isinstance(result, Violation)
    assert result.rule_id == "R_LEVERAGE_LIMIT"
    assert rule_leverage_limit(5.0, None) is None


def test_leverage_limit_at_boundary():
    """Leverage at exactly max_leverage → no violation."""
    result = rule_leverage_limit(1.0, 1.0)
    # Current implementation uses > check, so at-boundary is allowed
    assert result is None, f"Expected None, got {result}"
