"""
tests/gateway/test_r_daily_loss.py - R_DAILY_LOSS daily loss kill switch tests
"""
from apps.api.gateway.rules import rule_daily_loss
from apps.api.gateway.types import Violation


def test_daily_loss_within():
    """Daily losses within max_daily_loss_inr → no violation (with state)."""
    state = {"_daily_loss_paise": 100}
    result = rule_daily_loss(50, 500, "m1", state)
    assert result is None


def test_daily_loss_kill_switch():
    """Daily losses reaching max_daily_loss_inr → violation (kill switch)."""
    state = {"_daily_loss_paise": 600}
    result = rule_daily_loss(100, 500, "m1", state)
    assert isinstance(result, Violation)
    assert result.rule_id == "R_DAILY_LOSS"


def test_daily_loss_no_limit():
    """max_daily_loss_inr=0 means no limit."""
    state = {"_daily_loss_paise": 100}
    result = rule_daily_loss(100, 0, "m1", state)
    assert result is None


def test_daily_loss_no_state():
    """No state → no check."""
    result = rule_daily_loss(100, 500, "m1", None)
    assert result is None


def test_daily_loss_exceeds_limit():
    """Order would cause daily losses to exceed max → violation."""
    state = {"_daily_loss_paise": 100}
    result = rule_daily_loss(500, 500, "m1", state)
    assert isinstance(result, Violation)
    assert result.rule_id == "R_DAILY_LOSS"


def test_daily_loss_ignore_previous_losses_when_under_limit():
    """Order that keeps losses under limit → no violation even if order amount is large."""
    state = {"_daily_loss_paise": 100}
    # Order of 200, current losses 100, max 500 → total 300 < 500, allowed
    result = rule_daily_loss(200, 500, "m1", state)
    assert result is None, f"Expected None, got {result}"
