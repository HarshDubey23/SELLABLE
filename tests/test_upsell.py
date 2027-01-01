"""Tests for the deterministic upsell engine."""
from apps.api.gateway.types import Mission
from apps.api.products import CATALOG
from apps.api.upsell.engine import find_upgrade_candidates


def _mission() -> Mission:
    return Mission(
        mission_id="m-upsell",
        intent="cricket bat",
        budget_paise=1_000_000,
        allowed_categories=("cricket",),
        forbidden_categories=(),
        upsell_cap=1.3,
        expires_at=4_102_444_800,
    )


def _upgrade_skus(base_sku: str) -> set[str]:
    candidates = find_upgrade_candidates(
        base_sku,
        CATALOG,
        _mission(),
        CATALOG[base_sku]["price_paise"],
    )
    return {c["to_sku"] for c in candidates}


def test_exact_0_3_rating_upgrade_qualifies():
    # XBAT-002 (3.7) -> XBAT-004 (4.0) is +0.3 (0.2999999999999998 in float).
    assert "XBAT-004" in _upgrade_skus("XBAT-002")


def test_0_2_rating_upgrade_does_not_qualify():
    # XBAT-002 (3.7) -> XBAT-003 (3.9) is +0.2.
    assert "XBAT-003" not in _upgrade_skus("XBAT-002")


def test_0_4_rating_upgrade_qualifies():
    # XBAT-002 (3.7) -> BAT-001 (4.1) is +0.4.
    assert "BAT-001" in _upgrade_skus("XBAT-002")
