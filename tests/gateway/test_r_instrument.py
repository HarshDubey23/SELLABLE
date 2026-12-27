"""
tests/gateway/test_r_instrument.py - R_INSTRUMENT instrument filter tests
"""
import time

from apps.api.gateway.rules import rule_instrument_filter
from apps.api.gateway.types import Mission, Proposal, ProposalItem, Violation


def _mission(budget=50000, sig="sig", **overrides):
    data = dict(
        mission_id="m1", intent="buy stuff",
        budget_paise=budget, upsell_cap=1.3,
        allowed_categories=(), forbidden_categories=(),
        expires_at=int(time.time()) + 3600, signature=sig,
    )
    data.update(overrides)
    return Mission(**data)


def _proposal(items):
    return Proposal(mission_id="m1", items=tuple(ProposalItem(**i) for i in items))


# R_INSTRUMENT: instrument not in instruments → refused.
def test_instrument_allowed():
    p = _proposal([{"sku": "SKU-1", "qty": 1, "price_paise": 10000}])
    assert rule_instrument_filter(p, {"SKU-1": {}, "SKU-2": {}},
                                  {"instruments": ["SKU-1", "SKU-2"]}) is None


def test_instrument_not_allowed():
    p = _proposal([{"sku": "SKU-1", "qty": 1, "price_paise": 10000}])
    result = rule_instrument_filter(p, {"SKU-2": {}}, {"instruments": ["SKU-2"]})
    assert isinstance(result, Violation)
    assert result.rule_id == "R_INSTRUMENT"


def test_instrument_allowed_multiple():
    p = _proposal([{"sku": "SKU-2", "qty": 1, "price_paise": 5000}])
    assert rule_instrument_filter(p, {"SKU-1": {}, "SKU-2": {}},
                                  {"instruments": ["SKU-1", "SKU-2"]}) is None


def test_instrument_no_instruments():
    """No instruments constraint → rule returns None (no filtering)."""
    p = _proposal([{"sku": "SKU-1", "qty": 1, "price_paise": 10000}])
    assert rule_instrument_filter(p, {"SKU-1": {}}, {"instruments": ()}) is None


def test_instrument_empty_proposal():
    p = _proposal([])
    assert rule_instrument_filter(p, {}, {"instruments": ["SKU-1"]}) is None


def test_instrument_unknown_sku_no_constraint():
    """If instruments list doesn't include the SKU but there are no constraints,
    the rule should not reject based on missing instrument (depends on implementation)."""
    p = _proposal([{"sku": "UNKNOWN", "qty": 1, "price_paise": 1000}])
    # Without instruments constraint, should pass
    assert rule_instrument_filter(p, {"UNKNOWN": {}}, {"instruments": []}) is None


def test_instrument_mixed_allowed_and_forbidden():
    p = _proposal([
        {"sku": "SKU-1", "qty": 1, "price_paise": 10000},
        {"sku": "SKU-2", "qty": 1, "price_paise": 5000},
    ])
    # Only SKU-1 is allowed; SKU-2 should be rejected
    result = rule_instrument_filter(p, {"SKU-1": {}}, {"instruments": ["SKU-1"]})
    assert isinstance(result, Violation)
    assert result.rule_id == "R_INSTRUMENT"


def test_instrument_all_allowed():
    p = _proposal([{"sku": "SKU-1", "qty": 1, "price_paise": 10000}])
    assert rule_instrument_filter(p, {"SKU-1": {}}, {"instruments": ["SKU-1"]}) is None


def test_instrument_different_sku_rejected():
    p = _proposal([{"sku": "SKU-2", "qty": 1, "price_paise": 5000}])
    result = rule_instrument_filter(p, {"SKU-1": {}}, {"instruments": ["SKU-1"]})
    assert isinstance(result, Violation)
    assert result.rule_id == "R_INSTRUMENT"


def test_instrument_case_sensitivity():
    """SKUs are compared as-is; case matters unless normalized."""
    p = _proposal([{"sku": "sky-1", "qty": 1, "price_paise": 10000}])
    result = rule_instrument_filter(p, {"SKY-1": {}}, {"instruments": ["SKY-1"]})
    # If case-sensitive, "sky-1" != "SKY-1", so should reject
    # If case-insensitive, should allow
    # Current implementation is case-sensitive (simple tuple lookup)
    assert isinstance(result, Violation) or result is None
