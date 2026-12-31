"""The ACP checkout session lifecycle: create, update, complete, cancel.

Every response, accepted or refused, is checked against the published ACP
2026-04-17 JSON Schema. Payments run on the simulated provider.
"""
import json
import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from apps.api import execution as ex
from apps.api import execution_provider, tools
from apps.api.gateway.mission_verify import dumps, sign_mission
from apps.api.main import app
from apps.api.mandates.mandates import (
    CartMandate,
    IntentMandate,
    sign_cart,
    sign_intent,
)
from apps.api.protocols import acp
from apps.api.store import db as store

SCHEMA = json.loads(
    (Path(__file__).parent / "fixtures" / "acp"
     / "schema.agentic_checkout.2026-04-17.json").read_text(encoding="utf-8"))
SESSIONS = "/protocol/acp/checkout_sessions"
BAT = [{"id": "BAT-001", "quantity": 1}]          # Rs 1,499
BAT_PRICE = 149900

client = TestClient(app)


@pytest.fixture(autouse=True)
def _simulated_payments(monkeypatch):
    monkeypatch.setenv("RAZORPAY_KEY_ID", "")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", "")
    execution_provider._SIMULATED_SINGLETON._orders.clear()


def _post(path: str, body: dict | None = None, *, expect: int) -> dict:
    """POST, check the status code, and check the body against the schema."""
    resp = client.post(SESSIONS + path, json=body,
                       headers={"X-API-Key": os.environ["APP_API_KEY"]})
    assert resp.status_code == expect, resp.text
    if expect >= 400:
        shape = "Error"
    elif resp.json()["status"] == "completed":
        shape = "CheckoutSessionWithOrder"
    else:
        shape = "CheckoutSession"
    Draft202012Validator(
        {"$defs": SCHEMA["$defs"], "$ref": f"#/$defs/{shape}"}
    ).validate(resp.json())
    return resp.json()


def _create(budget_paise: int = 500000, line_items: list | None = None,
            **extra) -> dict:
    mission = {
        "mission_id": f"m-acp-{time.time_ns()}",
        "intent": "buy a cricket bat",
        "budget_paise": budget_paise,
        "allowed_categories": ["cricket"],
        "forbidden_categories": [],
        "upsell_cap": 1.0,
        "expires_at": int(time.time()) + 3600,
    }
    mission["signature"] = sign_mission(dumps(mission))
    return _post("", {"mission": mission, "line_items": line_items or BAT, **extra},
                 expect=201)


def _mandates(session: dict) -> dict:
    """What the user's wallet signs for exactly the basket in `session`."""
    key = os.environ["USER_MANDATE_KEY"]
    now = int(time.time())
    mission_id = store.query_one(
        "SELECT mission_id FROM quotes WHERE quote_id = ?",
        (session["quote_id"],))["mission_id"]
    amount = session["totals"][0]["amount"]
    return {
        "intent_mandate": sign_intent(IntentMandate(
            mission_id=mission_id, user_id="u1", ceiling_paise=1000000,
            expires_at=now + 3600), key),
        "cart_mandate": sign_cart(CartMandate(
            mission_id=mission_id,
            cart_hash=session["metadata"]["executor"]["data"]["proposal_hash"],
            amount_paise=amount, signed_at=now, expires_at=now + 3600), key),
    }


def _orders() -> int:
    return len(execution_provider._SIMULATED_SINGLETON._orders)


def _status(session: dict) -> str:
    return store.query_one("SELECT status FROM acp_sessions WHERE session_id = ?",
                           (session["id"],))["status"]


# ------------------------------------------------------------ one per route

def test_create_returns_a_priced_session():
    session = _create(line_items=[{"id": "BAT-001", "quantity": 2}])
    assert session["status"] == "ready_for_payment"
    assert session["protocol"] == {"version": acp.ACP_VERSION} == {"version": "2026-04-17"}
    assert session["totals"][0]["amount"] == 2 * BAT_PRICE
    assert session["metadata"]["executor"]["data"]["decision"] == "APPROVE"


def test_update_runs_the_gateway_on_the_new_basket():
    session = _create(budget_paise=200000)
    over = _post(f"/{session['id']}",
                 {"line_items": [{"id": "BAT-001", "quantity": 2}]}, expect=200)
    assert over["status"] == "not_ready_for_payment"
    assert over["messages"][0]["type"] == "error"
    _post(f"/{session['id']}/complete", _mandates(over), expect=409)

    back = _post(f"/{session['id']}", {"line_items": BAT}, expect=200)
    assert back["status"] == "ready_for_payment"
    assert back["quote_id"] != session["quote_id"]
    assert back["metadata"]["executor"]["seq"] > session["metadata"]["executor"]["seq"]


def test_complete_places_one_order():
    session = _create()
    done = _post(f"/{session['id']}/complete", _mandates(session), expect=200)
    assert done["status"] == "completed"
    assert done["order"]["checkout_session_id"] == session["id"]
    assert done["order"]["permalink_url"].endswith(f"/checkout/{done['order']['id']}")
    assert tools.orders[done["order"]["id"]]["amount_paise"] == BAT_PRICE


def test_cancel_closes_the_session():
    session = _create()
    assert _post(f"/{session['id']}/cancel", expect=200)["status"] == "canceled"


# ----------------------------------------------------------------- refusals

def test_complete_after_cancel_is_refused():
    session = _create()
    _post(f"/{session['id']}/cancel", expect=200)
    _post(f"/{session['id']}/complete", _mandates(session), expect=409)
    _post(f"/{session['id']}", {"line_items": BAT}, expect=409)
    _post(f"/{session['id']}/cancel", expect=405)
    assert _orders() == 0


def test_double_complete_is_refused():
    session = _create()
    _post(f"/{session['id']}/complete", _mandates(session), expect=200)
    _post(f"/{session['id']}/complete", _mandates(session), expect=409)
    _post(f"/{session['id']}/cancel", expect=405)
    assert _orders() == 1


def test_complete_with_a_changed_basket_is_refused():
    """The user signed for one bat. The agent then changes the basket."""
    session = _create()
    signed_for_one = _mandates(session)
    changed = _post(f"/{session['id']}",
                    {"line_items": [{"id": "BAT-001", "quantity": 2}]}, expect=200)
    refused = _post(f"/{session['id']}/complete", signed_for_one, expect=403)
    assert refused["code"] == "MANDATE_CART_MISMATCH"
    assert _orders() == 0

    # Nothing was paid, so the user can sign the new basket and finish.
    _post(f"/{session['id']}/complete", _mandates(changed), expect=200)


def test_complete_without_mandates_is_refused():
    session = _create()
    refused = _post(f"/{session['id']}/complete", {}, expect=422)
    assert refused["code"] == "MANDATE_MISSING"
    assert _status(session) == "ready_for_payment"


def test_expired_quote_is_refused_until_the_client_updates():
    session = _create()
    tools.quotes[session["quote_id"]]["expires_at"] = 0
    refused = _post(f"/{session['id']}/complete", _mandates(session), expect=409)
    assert refused["code"] == "QUOTE_EXPIRED"
    assert _orders() == 0

    renewed = _post(f"/{session['id']}", {}, expect=200)
    assert renewed["line_items"] == session["line_items"]
    _post(f"/{session['id']}/complete", _mandates(renewed), expect=200)


def test_update_cannot_drop_the_protocol_scope():
    """R12's ceiling was set at create and must hold for every later basket."""
    session = _create(protocol_scope={"amount_ceiling_paise": 200000})
    assert session["status"] == "ready_for_payment"
    over = _post(f"/{session['id']}",
                 {"line_items": [{"id": "BAT-001", "quantity": 2}],
                  "protocol_scope": None}, expect=200)
    assert over["metadata"]["executor"]["data"]["rule_id"] == "R12_PROTOCOL_SCOPE"


def test_update_that_loses_to_a_complete_changes_nothing(monkeypatch):
    session = _create()
    real_submit = acp.tool_submit_proposal

    async def complete_starts_meanwhile(req):
        store.execute("UPDATE acp_sessions SET status = 'complete_in_progress'")
        return await real_submit(req)

    monkeypatch.setattr(acp, "tool_submit_proposal", complete_starts_meanwhile)
    _post(f"/{session['id']}", {"line_items": BAT}, expect=409)
    row = store.query_one("SELECT approve_seq FROM acp_sessions")
    assert row["approve_seq"] == session["metadata"]["executor"]["seq"]


# --------------------------------------------------------- payment outcomes

def _provider_raises(monkeypatch, error: Exception) -> None:
    def create_order(**kwargs):
        raise error
    monkeypatch.setattr(execution_provider._SIMULATED_SINGLETON,
                        "create_order", create_order)


def test_unknown_payment_result_stays_pending(monkeypatch):
    session = _create()
    with monkeypatch.context() as m:
        _provider_raises(m, ex.AmbiguousRemoteOutcome("timed out"))
        pending = _post(f"/{session['id']}/complete", _mandates(session), expect=202)
    assert pending["status"] == "complete_in_progress"
    assert "order" not in pending
    execution = ex.get(pending["metadata"]["execution_id"])
    assert execution["state"] == ex.RECONCILIATION_REQUIRED

    # The provider works again, but paying now could charge the user twice.
    _post(f"/{session['id']}/complete", _mandates(session), expect=409)
    _post(f"/{session['id']}", {"line_items": BAT}, expect=409)
    _post(f"/{session['id']}/cancel", expect=405)
    assert len(ex.list_executions()) == 1


def test_failed_payment_needs_a_new_approval(monkeypatch):
    session = _create()
    with monkeypatch.context() as m:
        _provider_raises(m, ex.DefiniteRemoteFailure("BAD_REQUEST_ERROR", "declined"))
        failed = _post(f"/{session['id']}/complete", _mandates(session), expect=502)
    assert failed["type"] == "processing_error"
    assert _status(session) == "not_ready_for_payment"
    _post(f"/{session['id']}/complete", _mandates(session), expect=409)

    renewed = _post(f"/{session['id']}", {}, expect=200)
    _post(f"/{session['id']}/complete", _mandates(renewed), expect=200)
    assert _orders() == 1


# ------------------------------------------------------------ bad requests

def test_bad_requests_get_an_acp_error():
    session = _create()
    assert _post("/cs_missing/complete", {}, expect=404)["code"] == "not_found"
    _post(f"/{session['id']}", {"line_items": []}, expect=400)
    _post(f"/{session['id']}", {"line_items": [{"id": "NO-SUCH-SKU"}]}, expect=400)
    _post("", {"line_items": BAT}, expect=422)     # no mission


@pytest.mark.parametrize("path", ["", "/cs_x", "/cs_x/complete", "/cs_x/cancel"])
def test_every_route_needs_the_api_key(path):
    resp = client.post(SESSIONS + path, json={})
    assert resp.status_code == 401
