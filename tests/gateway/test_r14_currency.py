"""R14_CURRENCY: multi-currency data model, minor-unit table, gateway refusal,
and money-boundary INR-only guard (#143 PR 1).
"""
from __future__ import annotations

import hashlib
import hmac
from dataclasses import replace

import pytest

from apps.api.gateway.engine import evaluate
from apps.api.gateway.registry import RULE_REGISTRY
from apps.api.gateway.structured import RULE_INFO, evaluate_full
from apps.api.gateway.types import Mission, Proposal, ProposalItem, canonical_json, signed_fields
from apps.api.money_types import MINOR_DIGITS, Money, MoneyError, currency_minor_digits
from mcp_server import check as mcp_check

KEY = b"old-key"
# Signed by the code before `currency` existed. Never regenerate: proves old missions still verify.
OLD_MISSION = Mission(
    mission_id="m_old",
    intent="Buy books",
    budget_paise=200000,
    allowed_categories=("books",),
    forbidden_categories=("electronics",),
    upsell_cap=1.0,
    expires_at=4102444800,
    signature="d682f6b7b3c40c25f1184dc96663a703827d7de7abd1ac3e10b1ca702b218c44",
)

CATALOG = {
    "BOOK-INR-IMPLICIT": {"price_paise": 50000, "category": "books", "floor_paise": 0, "ceiling_paise": 500000},
    "BOOK-INR": {"price_paise": 50000, "category": "books", "currency": "INR", "floor_paise": 0, "ceiling_paise": 500000},
    "BOOK-USD": {"price_paise": 2500, "category": "books", "currency": "USD", "floor_paise": 0, "ceiling_paise": 50000},
    "BOOK-USD-EXPENSIVE": {"price_paise": 99999999, "category": "books", "currency": "USD", "floor_paise": 0, "ceiling_paise": 999999999},
    "BOOK-JPY": {"price_paise": 1500, "category": "books", "currency": "JPY", "floor_paise": 0, "ceiling_paise": 50000},
    "BOOK-LOWER": {"price_paise": 2500, "category": "books", "currency": "usd", "floor_paise": 0, "ceiling_paise": 50000},
    "BOOK-BAD": {"price_paise": 2500, "category": "books", "currency": "XYZ", "floor_paise": 0, "ceiling_paise": 50000},
}


def _verify(blob: str, sig: str) -> bool:
    return hmac.compare_digest(hmac.new(KEY, blob.encode(), hashlib.sha256).hexdigest(), sig)


def _sign(mission: Mission) -> Mission:
    sig = hmac.new(KEY, canonical_json(signed_fields(mission)).encode(), hashlib.sha256).hexdigest()
    return replace(mission, signature=sig)


def _judge(items: list[tuple[str, int]], *, mission: Mission, verify=_verify) -> str | None:
    args = {
        "mission": mission,
        "catalog": CATALOG,
        "verify_fn": verify,
        "now_ts": 1,
        "proposal": Proposal(
            mission.mission_id,
            tuple(ProposalItem(sku, qty, CATALOG[sku]["price_paise"]) for sku, qty in items),
        ),
    }
    verdict, full = evaluate(**args), evaluate_full(**args)
    first = full["first_failure"]
    assert verdict.decision.value == full["decision"]
    assert verdict.rule_id == (first["rule_id"] if first else None)
    return verdict.rule_id


def test_old_mission_signed_before_currency_field_still_verifies():
    assert _judge([("BOOK-INR-IMPLICIT", 1)], mission=OLD_MISSION) is None
    assert _judge([("BOOK-INR", 1)], mission=OLD_MISSION) is None


def test_adding_currency_to_old_mission_breaks_signature():
    tampered = replace(OLD_MISSION, currency="USD")
    assert _judge([("BOOK-USD", 1)], mission=tampered) == "R9_SIGNATURE"


def test_matching_usd_and_jpy_missions_approve_in_gateway():
    usd_mission = _sign(
        Mission("m_usd", "Buy US books", 10000, ("books",), (), 1.0, 4102444800, currency="USD")
    )
    assert _judge([("BOOK-USD", 2)], mission=usd_mission) is None

    jpy_mission = _sign(
        Mission("m_jpy", "Buy JP books", 5000, ("books",), (), 1.0, 4102444800, currency="JPY")
    )
    assert _judge([("BOOK-JPY", 2)], mission=jpy_mission) is None


def test_mixed_currency_basket_is_refused_with_r14_currency():
    usd_mission = _sign(
        Mission("m_usd_mix", "Buy US books", 100000, ("books",), (), 1.0, 4102444800, currency="USD")
    )
    assert _judge([("BOOK-USD", 1), ("BOOK-INR", 1)], mission=usd_mission) == "R14_CURRENCY"
    assert _judge([("BOOK-USD", 1)], mission=OLD_MISSION) == "R14_CURRENCY"


def test_r14_currency_runs_before_r1_budget():
    # Over-budget item in wrong currency must fail with R14_CURRENCY, not R1_BUDGET.
    assert _judge([("BOOK-USD-EXPENSIVE", 1)], mission=OLD_MISSION) == "R14_CURRENCY"


@pytest.mark.parametrize("bad_ccy", ["usd", "inr", "XYZ", ""])
def test_unknown_or_lowercase_mission_currency_fails_r14_currency(bad_ccy):
    bad_mission = _sign(
        Mission("m_bad", "Bad ccy", 100000, ("books",), (), 1.0, 4102444800, currency=bad_ccy)
    )
    assert _judge([("BOOK-INR", 1)], mission=bad_mission) == "R14_CURRENCY"


@pytest.mark.parametrize("sku", ["BOOK-LOWER", "BOOK-BAD"])
def test_unknown_or_lowercase_item_currency_fails_r14_currency(sku):
    assert _judge([(sku, 1)], mission=OLD_MISSION) == "R14_CURRENCY"


def test_minor_digits_single_table_and_money_path_refuses_unknown_codes():
    assert mcp_check.MINOR_DIGITS is MINOR_DIGITS
    assert currency_minor_digits("INR") == 2
    assert currency_minor_digits("USD") == 2
    assert currency_minor_digits("JPY") == 0
    assert currency_minor_digits("KWD") == 3

    for bad in ("XYZ", "usd", ""):
        with pytest.raises(MoneyError):
            currency_minor_digits(bad)
        with pytest.raises(MoneyError):
            Money(paise=100, currency=bad)

    assert Money(paise=1500, currency="JPY").currency == "JPY"
    assert Money(paise=2500, currency="USD").currency == "USD"


def test_r14_currency_is_registered_before_r1_budget_everywhere():
    reg_ids = [r["rule_id"] for r in RULE_REGISTRY]
    assert "R14_CURRENCY" in reg_ids
    assert reg_ids.index("R14_CURRENCY") < reg_ids.index("R1_BUDGET")
    assert [r["rule_id"] for r in RULE_INFO] == reg_ids


def test_non_inr_mission_is_refused_at_money_boundary_without_calling_provider(monkeypatch):
    import os

    from fastapi.testclient import TestClient

    from apps.api import execution_provider as ep
    from apps.api import tools
    from apps.api.main import app

    usd_sku = "TEST-USD-ITEM-143"
    monkeypatch.setitem(
        tools.CATALOG,
        usd_sku,
        {
            "sku": usd_sku,
            "name": "USD Book",
            "category": "books",
            "price_paise": 2500,
            "currency": "USD",
            "floor_paise": 1000,
            "ceiling_paise": 5000,
            "in_stock": True,
        },
    )

    class FailIfCalledProvider:
        name = ep.SIMULATED

        def create_order(self, **kw):
            raise AssertionError("non-INR mission must never reach payment provider")

        def find_order_by_correlation(self, **kw):
            raise AssertionError("non-INR mission must never reach payment provider")

    monkeypatch.setattr(ep, "get_provider", lambda: FailIfCalledProvider())

    mission_obj = Mission(
        mission_id="MSN-USD-GUARD-143",
        intent="Buy USD book",
        budget_paise=10000,
        allowed_categories=("books",),
        forbidden_categories=(),
        upsell_cap=1.0,
        expires_at=4102444800,
        currency="USD",
    )
    hmac_key = os.environ["MISSION_HMAC_KEY"].encode()
    sig = hmac.new(hmac_key, canonical_json(signed_fields(mission_obj)).encode(), hashlib.sha256).hexdigest()
    mission_dict = {
        "mission_id": mission_obj.mission_id,
        "intent": mission_obj.intent,
        "budget_paise": mission_obj.budget_paise,
        "allowed_categories": list(mission_obj.allowed_categories),
        "forbidden_categories": list(mission_obj.forbidden_categories),
        "upsell_cap": mission_obj.upsell_cap,
        "expires_at": mission_obj.expires_at,
        "currency": mission_obj.currency,
        "signature": sig,
    }

    client = TestClient(app)
    headers = {"X-API-Key": "test_app_api_key"}

    q_res = client.post(
        "/tools/quote",
        json={"mission_id": mission_dict["mission_id"], "items": [{"sku": usd_sku, "qty": 1}]},
        headers=headers,
    )
    assert q_res.status_code == 200, q_res.text
    quote_id = q_res.json()["quote_id"]

    from tests.hardening.test_hardening import _hmac_cart, _hmac_intent

    p_res = client.post(
        "/tools/submit_proposal",
        json={"mission": mission_dict, "items": [{"sku": usd_sku, "qty": 1}], "justification": "USD test"},
        headers=headers,
    )
    assert p_res.status_code == 200, p_res.text
    p_body = p_res.json()
    p_data = p_body["data"]
    assert p_data["decision"] == "APPROVE", p_body
    ph = p_data["proposal_hash"]
    total_paise = q_res.json()["total_paise"]

    o_res = client.post(
        "/tools/create_order",
        json={
            "quote_id": quote_id,
            "proposal_hash": ph,
            "approve_seq": p_body["seq"],
            "intent_mandate": _hmac_intent(mission_obj.mission_id, mission_obj.budget_paise),
            "cart_mandate": _hmac_cart(mission_obj.mission_id, ph, total_paise),
        },
        headers={**headers, "X-Idempotency-Key": "idem-usd-guard-143"},
    )
    assert o_res.status_code == 422, o_res.text
    err = o_res.json()["detail"]["error"]
    assert err["error_code"] == "UNSUPPORTED_PAYMENT_CURRENCY"
    assert err["rule_id"] == "R14_CURRENCY"


def test_xcg_is_supported_iso_4217_currency():
    from apps.api.money_types import is_valid_currency

    assert is_valid_currency("XCG") is True
    assert currency_minor_digits("XCG") == 2
    assert Money(100, "XCG").currency == "XCG"


def test_confirm_over_paise_mission_stays_refused_on_http_submit_proposal():
    import os

    from fastapi.testclient import TestClient

    from apps.api import tools
    from apps.api.main import app

    sku = next(iter(tools.CATALOG))
    item_price = tools.CATALOG[sku]["price_paise"]
    item_cat = tools.CATALOG[sku]["category"]
    assert item_price > 100

    mission_obj = Mission(
        mission_id="MSN-CONFIRM-OVER-HTTP-143",
        intent="Buy above confirm_over_paise",
        budget_paise=item_price * 2,
        allowed_categories=(item_cat,),
        forbidden_categories=(),
        upsell_cap=1.0,
        expires_at=4102444800,
        confirm_over_paise=100,  # ₹1 threshold, basket is strictly above it
    )
    hmac_key = os.environ["MISSION_HMAC_KEY"].encode()
    sig = hmac.new(
        hmac_key, canonical_json(signed_fields(mission_obj)).encode(), hashlib.sha256
    ).hexdigest()
    mission_dict = {
        "mission_id": mission_obj.mission_id,
        "intent": mission_obj.intent,
        "budget_paise": mission_obj.budget_paise,
        "allowed_categories": list(mission_obj.allowed_categories),
        "forbidden_categories": list(mission_obj.forbidden_categories),
        "upsell_cap": mission_obj.upsell_cap,
        "expires_at": mission_obj.expires_at,
        "confirm_over_paise": mission_obj.confirm_over_paise,
        "signature": sig,
    }

    client = TestClient(app)
    res = client.post(
        "/tools/submit_proposal",
        json={"mission": mission_dict, "items": [{"sku": sku, "qty": 1}], "justification": "confirm test"},
        headers={"X-API-Key": "test_app_api_key"},
    )
    assert res.status_code == 200, res.text
    data = res.json()["data"]
    assert data["decision"] == "REJECT", data
    assert data["rule_id"] == "R9_SIGNATURE", data


def test_usd_approval_refused_after_restart_and_catalog_item_removal(monkeypatch):
    import os

    from fastapi.testclient import TestClient

    from apps.api import execution_provider as ep
    from apps.api import tools
    from apps.api.main import app
    from tests.hardening.test_hardening import _hmac_cart, _hmac_intent

    usd_sku = "TEST-USD-RESTART-REMOVED-143"
    monkeypatch.setitem(
        tools.CATALOG,
        usd_sku,
        {
            "sku": usd_sku,
            "name": "Ephemeral USD Book",
            "category": "books",
            "price_paise": 2500,
            "currency": "USD",
            "floor_paise": 1000,
            "ceiling_paise": 5000,
            "in_stock": True,
        },
    )

    class FailIfCalledProvider:
        name = ep.SIMULATED

        def create_order(self, **kw):
            raise AssertionError("non-INR approval must never reach payment provider")

        def find_order_by_correlation(self, **kw):
            raise AssertionError("non-INR approval must never reach payment provider")

    monkeypatch.setattr(ep, "get_provider", lambda: FailIfCalledProvider())

    mission_obj = Mission(
        mission_id="MSN-USD-RESTART-143",
        intent="Buy USD book then restart",
        budget_paise=10000,
        allowed_categories=("books",),
        forbidden_categories=(),
        upsell_cap=1.0,
        expires_at=4102444800,
        currency="USD",
    )
    hmac_key = os.environ["MISSION_HMAC_KEY"].encode()
    sig = hmac.new(
        hmac_key, canonical_json(signed_fields(mission_obj)).encode(), hashlib.sha256
    ).hexdigest()
    mission_dict = {
        "mission_id": mission_obj.mission_id,
        "intent": mission_obj.intent,
        "budget_paise": mission_obj.budget_paise,
        "allowed_categories": list(mission_obj.allowed_categories),
        "forbidden_categories": list(mission_obj.forbidden_categories),
        "upsell_cap": mission_obj.upsell_cap,
        "expires_at": mission_obj.expires_at,
        "currency": mission_obj.currency,
        "signature": sig,
    }

    client = TestClient(app)
    headers = {"X-API-Key": "test_app_api_key"}

    q_res = client.post(
        "/tools/quote",
        json={"mission_id": mission_dict["mission_id"], "items": [{"sku": usd_sku, "qty": 1}]},
        headers=headers,
    )
    assert q_res.status_code == 200, q_res.text
    quote_id = q_res.json()["quote_id"]
    total_paise = q_res.json()["total_paise"]

    p_res = client.post(
        "/tools/submit_proposal",
        json={"mission": mission_dict, "items": [{"sku": usd_sku, "qty": 1}], "justification": "USD restart test"},
        headers=headers,
    )
    assert p_res.status_code == 200, p_res.text
    p_body = p_res.json()
    assert p_body["data"]["decision"] == "APPROVE", p_body
    ph = p_body["data"]["proposal_hash"]

    # Simulate server restart (empty in-memory mission_state) AND item removed from catalog.
    tools.mission_state.pop(mission_obj.mission_id, None)
    tools.CATALOG.pop(usd_sku, None)

    o_res = client.post(
        "/tools/create_order",
        json={
            "quote_id": quote_id,
            "proposal_hash": ph,
            "approve_seq": p_body["seq"],
            "intent_mandate": _hmac_intent(mission_obj.mission_id, mission_obj.budget_paise),
            "cart_mandate": _hmac_cart(mission_obj.mission_id, ph, total_paise),
        },
        headers={**headers, "X-Idempotency-Key": "idem-usd-restart-removed-143"},
    )
    assert o_res.status_code == 422, o_res.text
    err = o_res.json()["detail"]["error"]
    assert err["error_code"] == "UNSUPPORTED_PAYMENT_CURRENCY"
    assert err["rule_id"] == "R14_CURRENCY"

