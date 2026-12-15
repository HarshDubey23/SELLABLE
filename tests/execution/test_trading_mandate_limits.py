"""Execution-level tests for the v2 trading-mandate limits in create_order.

These drive the real money path (signed mission -> quote -> gateway ->
approval binding -> create_order) with a signed intent mandate carrying
trading limits, and assert the refusal happens at execution — outside
the model — before any execution row is opened.

Units under test: mandate `*_inr` fields are whole INR rupees and are
converted to paise by the executor; `max_leverage` is a dimensionless
ratio (prospective position paise / ceiling_paise).
"""
import base64
import hashlib
import hmac
import json
import os
import time

import pytest
from fastapi.testclient import TestClient

from apps.api import execution as ex
from apps.api import tools
from apps.api.gateway.mission_verify import sign_mission
from apps.api.gateway.types import canonical_json
from apps.api.mandates.mandates import (
    CartMandate,
    IntentMandate,
    sign_cart,
    sign_intent,
)

SKU = "BAT-001"
PRICE = 149900  # paise, BAT-001 catalog price


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("RAZORPAY_KEY_ID", "")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", "")
    from apps.api.main import app
    return TestClient(app)


@pytest.fixture(autouse=True)
def _clean_provider():
    from apps.api import execution_provider as p
    p._SIMULATED_SINGLETON._orders.clear()
    yield


def _headers(idem: str) -> dict:
    return {"X-API-Key": os.environ["APP_API_KEY"],
            "X-Idempotency-Key": idem}


def _signed_mission(mission_id: str, budget_paise: int = 300000) -> dict:
    now = int(time.time())
    blob = {
        "mission_id": mission_id,
        "intent": "buy a cricket bat",
        "budget_paise": budget_paise,
        "allowed_categories": ("cricket",),
        "forbidden_categories": (),
        "upsell_cap": 1.0,
        "expires_at": now + 3600,
    }
    signature = sign_mission(canonical_json(blob))
    out = {k: (list(v) if isinstance(v, tuple) else v) for k, v in blob.items()}
    out["signature"] = signature
    return out


def _legacy_intent_blob(mission_id: str, ceiling_paise: int) -> dict:
    """A pre-v2 signed shopping mandate: payload shape before the trading
    fields existed, signed exactly as the old signer signed it."""
    now = int(time.time())
    payload = {"type": "intent_mandate", "version": 1,
               "mission_id": mission_id, "user_id": "u1",
               "ceiling_paise": ceiling_paise, "expires_at": now + 3600,
               "currency": "INR"}
    canonical = json.dumps(payload, sort_keys=True,
                           separators=(",", ":")).encode()
    mac = hmac.new(os.environ["USER_MANDATE_KEY"].encode(), canonical,
                   hashlib.sha256).digest()
    sig = base64.urlsafe_b64encode(mac).decode().rstrip("=")
    return {"payload": payload, "sig": sig}


def _authorize(client, mission_id: str, *, intent_kwargs: dict | None = None,
               legacy_intent: bool = False) -> dict:
    """Honest path up to (not including) create_order, with mandate variants."""
    mission = _signed_mission(mission_id)
    q = client.post("/tools/quote",
                    json={"items": [{"sku": SKU, "qty": 1}],
                          "mission_id": mission_id},
                    headers={"X-API-Key": os.environ["APP_API_KEY"]})
    assert q.status_code == 200, q.text
    quote = q.json()

    p = client.post("/tools/submit_proposal",
                    json={"mission": mission, "items": [{"sku": SKU, "qty": 1}]},
                    headers={"X-API-Key": os.environ["APP_API_KEY"]})
    assert p.status_code == 200, p.text
    body = p.json()
    assert body["data"]["decision"] == "APPROVE", body

    proposal_hash = body["data"]["proposal_hash"]
    amount = quote["total_paise"]
    key = os.environ["USER_MANDATE_KEY"]
    now = int(time.time())
    if legacy_intent:
        intent = _legacy_intent_blob(mission_id, amount + 100000)
    else:
        kwargs = dict(mission_id=mission_id, user_id="u1",
                      ceiling_paise=amount + 100000, expires_at=now + 3600)
        kwargs.update(intent_kwargs or {})
        intent = sign_intent(IntentMandate(**kwargs), key)
    cart = sign_cart(CartMandate(
        mission_id=mission_id, cart_hash=proposal_hash,
        amount_paise=amount, signed_at=now, expires_at=now + 3600), key)
    return {
        "quote_id": quote["quote_id"],
        "proposal_hash": proposal_hash,
        "approve_seq": body["seq"],
        "intent_mandate": intent,
        "cart_mandate": cart,
    }


def _order(auth: dict) -> dict:
    return {"quote_id": auth["quote_id"],
            "proposal_hash": auth["proposal_hash"],
            "approve_seq": auth["approve_seq"],
            "intent_mandate": auth["intent_mandate"],
            "cart_mandate": auth["cart_mandate"]}


def _seed_filled_order(mission_id: str, amount_paise: int) -> None:
    tools.orders[f"order_seed_{mission_id}"] = {
        "order_id": f"order_seed_{mission_id}",
        "amount_paise": amount_paise,
        "quote_id": "seed",
        "mission_id": mission_id,
        "proposal_hash": "seed",
        "idempotency_key": f"seed-{mission_id}",
        "status": "created",
        "created_at": int(time.time()),
    }


# ------------------------------------------------------- position vs loss

def test_position_limit_counts_filled_position_at_zero_loss(client):
    """A position held at zero loss still counts toward the position limit.

    Regression: current_position used to read the daily-loss counter, so
    with zero loss recorded this order sailed through. Position now sums
    filled orders, and losses never inflate it.
    """
    mission_id = "m-pos-zero-loss"
    _seed_filled_order(mission_id, PRICE)
    tools._daily_loss[mission_id] = 0
    # The position ledger and the loss ledger are separate numbers.
    assert tools._current_position_paise(mission_id) == PRICE
    assert tools._daily_loss[mission_id] == 0

    # max_position_inr=2000 INR = 200000 paise; seed (149900) + this order
    # (149900) = 299800 paise prospective — over the cap.
    auth = _authorize(client, mission_id, intent_kwargs={
        "max_position_inr": 2000, "max_leverage": 10.0})
    r = client.post("/tools/create_order", json=_order(auth),
                    headers=_headers("idem-pos-zero-loss"))
    assert r.status_code == 403, r.text
    err = r.json()["detail"]["error"]
    assert err["error_code"] == "POSITION_LIMIT_EXCEEDED"
    assert err["rule_id"] == "R_POSITION_LIMIT"
    assert tools._daily_loss[mission_id] == 0
    assert len(ex.list_executions()) == 0, "refusal must precede execution"


# ---------------------------------------------------------------- leverage

def test_leverage_cap_refuses_order_within_budget(client):
    """Within mission budget and mandate ceiling, above the leverage cap.

    Leverage = prospective position / ceiling = 149900 / 300000 ~= 0.50,
    which exceeds max_leverage=0.4 even though the single order is well
    inside the Rs 3,000 budget. R1 alone would have approved it.
    """
    mission_id = "m-lev-cap"
    auth = _authorize(client, mission_id, intent_kwargs={
        "ceiling_paise": 300000, "max_leverage": 0.4})
    r = client.post("/tools/create_order", json=_order(auth),
                    headers=_headers("idem-lev-cap"))
    assert r.status_code == 403, r.text
    err = r.json()["detail"]["error"]
    assert err["error_code"] == "LEVERAGE_LIMIT_EXCEEDED"
    assert err["rule_id"] == "R_LEVERAGE_LIMIT"
    assert len(ex.list_executions()) == 0, "refusal must precede execution"


def test_trading_mandate_within_limits_executes(client):
    """Positive control: a trading mandate within every limit executes.

    Also pins the units: max_order_inr=2000 means Rs 2,000 = 200000
    paise, so the Rs 1,499 order is within it.
    """
    mission_id = "m-trading-ok"
    auth = _authorize(client, mission_id, intent_kwargs={
        "ceiling_paise": 300000,
        "instruments": (SKU,),
        "max_order_inr": 2000,
        "max_position_inr": 2000,
        "max_leverage": 1.0,
        "max_daily_loss_inr": 1000,
    })
    r = client.post("/tools/create_order", json=_order(auth),
                    headers=_headers("idem-trading-ok"))
    assert r.status_code == 200, r.text
    assert r.json()["execution_state"] == ex.EXECUTED


# ------------------------------------------------------- legacy mandates

def test_legacy_signed_shopping_mandate_without_trading_fields_executes(client):
    """Existing signed shopping mandates remain compatible.

    The legacy payload has no max_leverage field. Absent must mean "no
    limit", not the dataclass default of 1.0: with a filled seed order
    the prospective position (299800 paise) over the ceiling (249900
    paise) exceeds 1.0, yet the order executes as it did pre-v2.
    """
    mission_id = "m-legacy-shopping"
    _seed_filled_order(mission_id, PRICE)
    auth = _authorize(client, mission_id, legacy_intent=True)
    r = client.post("/tools/create_order", json=_order(auth),
                    headers=_headers("idem-legacy-shopping"))
    assert r.status_code == 200, r.text
    assert r.json()["execution_state"] == ex.EXECUTED
