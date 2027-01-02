"""The negotiation transcript does its own arithmetic.

A saving is a claim about money, so the server computes it from the
stored ceiling and the stored final offer. A page that subtracts two
numbers it was handed can be made to show any saving at all; a number
derived from rows cannot.

The other thing the transcript has to carry is `clamped`: the flag that
says a model asked for a price outside the merchant's bounds and the
bounds layer pulled it back. That is the entire negotiation safety story,
so it is reported per offer rather than summarised away.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("RAZORPAY_KEY_ID", "")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", "")
    from apps.api.main import app
    c = TestClient(app)
    # conftest sets APP_API_KEY, so the mutating negotiation routes are
    # gated. The transcript read is deliberately open.
    c.headers.update({"X-API-Key": "test_app_api_key"})
    return c


CEILING = 249900
FLOOR = 180000


def _start(client, **over):
    body = {"mission_id": "MSN-NEG-T1", "sku": "BAT-002", "qty": 1,
            "floor_paise": FLOOR, "ceiling_paise": CEILING,
            "buyer_budget_paise": 300000, "max_turns": 3,
            "llm_enabled": False}
    body.update(over)
    r = client.post("/negotiation/start", json=body)
    assert r.status_code == 200, r.text
    return r.json()["negotiation_id"]


def test_transcript_reports_savings_computed_from_stored_rows(client):
    nid = _start(client)
    client.post(f"/negotiation/{nid}/run", json={"llm_enabled": False})

    r = client.get(f"/negotiation/{nid}/transcript")
    assert r.status_code == 200
    t = r.json()

    assert t["original_price_paise"] == CEILING, \
        "the baseline is the merchant's stored ceiling, not a client input"
    if t["final_price_paise"] is not None:
        assert t["savings_paise"] == max(0, CEILING - t["final_price_paise"])
        assert t["savings_paise"] >= 0, "a negotiation never invents a loss"
    else:
        assert t["savings_paise"] is None, \
            "no agreed price means no saving may be claimed"


def test_every_offer_declares_whether_policy_clamped_it(client):
    nid = _start(client)
    client.post(f"/negotiation/{nid}/run", json={"llm_enabled": False})
    t = client.get(f"/negotiation/{nid}/transcript").json()

    assert t["turns"], "a completed negotiation has turns"
    for turn in t["turns"]:
        for side in ("buyer_offer", "merchant_offer"):
            offer = turn.get(side)
            if offer is None:
                continue
            assert "clamped" in offer
            assert offer["clamped"] == (
                offer["price_paise"] != offer["raw_price_paise"])
            assert offer["clamp_delta_paise"] == (
                offer["raw_price_paise"] - offer["price_paise"])


def test_no_recorded_price_ever_escapes_the_merchant_bounds(client):
    """The clamp is the point: raw may be anything, recorded may not."""
    nid = _start(client)
    client.post(f"/negotiation/{nid}/run", json={"llm_enabled": False})
    t = client.get(f"/negotiation/{nid}/transcript").json()

    for turn in t["turns"]:
        for side in ("buyer_offer", "merchant_offer"):
            offer = turn.get(side)
            if offer is None:
                continue
            assert FLOOR <= offer["price_paise"] <= CEILING, (
                f"{side} recorded {offer['price_paise']} outside "
                f"[{FLOOR}, {CEILING}] — the bounds layer did not hold")


def test_qty_greater_than_one_keeps_all_offers_within_per_unit_bounds(client):
    """With qty=2, turn-1 merchant offer stays at per-unit ceiling and all offers stay in [FLOOR, CEILING]."""
    nid = _start(client, qty=2)
    client.post(f"/negotiation/{nid}/run", json={"llm_enabled": False})

    r = client.get(f"/negotiation/{nid}/transcript")
    assert r.status_code == 200
    t = r.json()

    assert t["qty"] == 2
    assert t["turns"], "a completed negotiation has turns"

    turn1_merchant = t["turns"][0]["merchant_offer"]
    assert turn1_merchant is not None
    assert turn1_merchant["price_paise"] == CEILING
    assert turn1_merchant["raw_price_paise"] == CEILING
    assert turn1_merchant["clamped"] is False
    assert turn1_merchant["qty"] == 2

    for turn in t["turns"]:
        for side in ("buyer_offer", "merchant_offer"):
            offer = turn.get(side)
            if offer is None:
                continue
            assert FLOOR <= offer["price_paise"] <= CEILING, (
                f"{side} recorded {offer['price_paise']} outside "
                f"[{FLOOR}, {CEILING}] for qty=2")
            assert offer["qty"] == 2


def test_qty_two_total_exactly_at_budget_is_accepted(client):
    nid = _start(client, qty=2, buyer_budget_paise=FLOOR * 2)
    r = client.post(f"/negotiation/{nid}/run", json={"llm_enabled": False})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "accepted"
    assert body["final_price_paise"] == FLOOR
    assert body["final_price_paise"] * 2 == FLOOR * 2


def test_qty_two_total_one_paisa_over_budget_is_not_accepted(client):
    nid = _start(client, qty=2, buyer_budget_paise=FLOOR * 2 - 1)
    r = client.post(f"/negotiation/{nid}/run", json={"llm_enabled": False})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "walked_away"
    assert body["final_price_paise"] is None


def test_qty_one_budget_behaviour_unchanged(client):
    nid_ok = _start(client, qty=1, buyer_budget_paise=FLOOR)
    r_ok = client.post(f"/negotiation/{nid_ok}/run", json={"llm_enabled": False})
    assert r_ok.status_code == 200, r_ok.text
    body_ok = r_ok.json()
    assert body_ok["status"] == "accepted"
    assert body_ok["final_price_paise"] == FLOOR

    nid_over = _start(client, qty=1, buyer_budget_paise=FLOOR - 1)
    r_over = client.post(f"/negotiation/{nid_over}/run", json={"llm_enabled": False})
    assert r_over.status_code == 200, r_over.text
    body_over = r_over.json()
    assert body_over["status"] == "walked_away"
    assert body_over["final_price_paise"] is None


def test_qty_two_original_repro_unit_149900_budget_200000_is_not_accepted(client):
    # Original repro: unit 149900 * qty 2 = 299800 > 200000
    nid_fixed = _start(
        client, sku="BAT-001", floor_paise=149900, ceiling_paise=149900,
        qty=2, buyer_budget_paise=200000,
    )
    r_fixed = client.post(f"/negotiation/{nid_fixed}/run", json={"llm_enabled": False})
    assert r_fixed.status_code == 200, r_fixed.text
    body_fixed = r_fixed.json()
    assert body_fixed["status"] == "walked_away"
    assert body_fixed["final_price_paise"] is None

    nid_range = _start(
        client, sku="BAT-001", floor_paise=119900, ceiling_paise=149900,
        qty=2, buyer_budget_paise=200000,
    )
    r_range = client.post(f"/negotiation/{nid_range}/run", json={"llm_enabled": False})
    assert r_range.status_code == 200, r_range.text
    body_range = r_range.json()
    assert body_range["status"] == "walked_away"
    assert body_range["final_price_paise"] is None


def test_accept_at_rejects_over_budget_last_buyer_offer_without_mutating_state(client):
    from apps.api.audit import chain as audit

    nid = _start(client, qty=2, buyer_budget_paise=FLOOR * 2 - 1)
    r_turn = client.post(f"/negotiation/{nid}/turn", json={"llm_enabled": False})
    assert r_turn.status_code == 200, r_turn.text

    before = client.get(f"/negotiation/{nid}").json()
    audit_len_before = len(audit._chain)
    assert before["status"] == "open"
    assert before["turns"][-1]["buyer_offer"]["price_paise"] == FLOOR

    r_accept = client.post(
        f"/negotiation/{nid}/accept_at",
        json={"reviewer": "ops", "reason": "manual override"},
    )
    assert r_accept.status_code == 409

    after = client.get(f"/negotiation/{nid}").json()
    assert after == before
    assert len(audit._chain) == audit_len_before


def test_accept_at_accepts_last_buyer_offer_exactly_at_budget(client):
    nid = _start(client, qty=2, buyer_budget_paise=FLOOR * 2)
    r_turn = client.post(f"/negotiation/{nid}/turn", json={"llm_enabled": False})
    assert r_turn.status_code == 200, r_turn.text

    r_accept = client.post(
        f"/negotiation/{nid}/accept_at",
        json={"reviewer": "ops", "reason": "within budget"},
    )
    assert r_accept.status_code == 200, r_accept.text
    body = r_accept.json()
    assert body["status"] == "accepted"
    assert body["final_price_paise"] == FLOOR


def test_clamped_turn_count_matches_the_offers(client):
    nid = _start(client)
    client.post(f"/negotiation/{nid}/run", json={"llm_enabled": False})
    t = client.get(f"/negotiation/{nid}/transcript").json()

    counted = sum(1 for turn in t["turns"]
                  for side in ("buyer_offer", "merchant_offer")
                  if (turn.get(side) or {}).get("clamped"))
    assert t["clamped_turn_count"] == counted


def test_an_unknown_negotiation_is_404(client):
    assert client.get("/negotiation/neg_nope/transcript").status_code == 404


# ─────────────────────────────────────────────────────────────────────
# The customer-side entry point. The agent routes above take a mission
# and a budget and are key-gated; this one takes a SKU and nothing else,
# which is what makes "the model cannot move the floor" a claim about
# the interface rather than about the caller's good manners.
# ─────────────────────────────────────────────────────────────────────

def test_the_demo_route_needs_no_key_and_accepts_no_bounds(client):
    from apps.api import ratelimit
    ratelimit.reset()

    unkeyed = TestClient(client.app)  # deliberately no X-API-Key
    r = unkeyed.post("/negotiation/demo", json={"sku": "BAT-002"})
    assert r.status_code == 200, r.text

    body = r.json()
    assert body["sku"] == "BAT-002"
    # Bounds came from the catalog, not from the request.
    from apps.api.products import CATALOG
    assert body["floor_paise"] == CATALOG["BAT-002"]["floor_paise"]
    assert body["ceiling_paise"] == CATALOG["BAT-002"]["ceiling_paise"]


def test_the_demo_route_ignores_any_bounds_a_caller_tries_to_send(client):
    """A floor of zero in the body must have no effect whatsoever."""
    from apps.api import ratelimit
    from apps.api.products import CATALOG
    ratelimit.reset()

    r = client.post("/negotiation/demo", json={
        "sku": "BAT-002", "floor_paise": 0, "ceiling_paise": 99999999,
        "buyer_budget_paise": 99999999, "max_turns": 99})
    assert r.status_code == 200
    body = r.json()
    assert body["floor_paise"] == CATALOG["BAT-002"]["floor_paise"]
    assert body["ceiling_paise"] == CATALOG["BAT-002"]["ceiling_paise"]
    for turn in body["turns"]:
        for side in ("buyer_offer", "merchant_offer"):
            offer = turn.get(side)
            if offer:
                assert offer["price_paise"] >= body["floor_paise"]


def test_the_demo_route_refuses_a_sku_with_no_server_side_floor(client):
    from apps.api import ratelimit
    ratelimit.reset()
    r = client.post("/negotiation/demo", json={"sku": "NOT-A-SKU"})
    assert r.status_code == 404
    assert r.json()["detail"]["error"]["error_code"] == "UNKNOWN_SKU"
