"""
tests/gateway/test_attack_lab.py

Proves all adversarial scenarios are blocked with 0 Razorpay calls.
This is the central security invariant test for SELLABLE.
"""
import pytest

from apps.api import money


def _setup_env(monkeypatch):
    monkeypatch.setenv("MISSION_HMAC_KEY", "testmissionhmackey1234567890abc1")
    monkeypatch.setenv("USER_MANDATE_KEY", "testmandatekey1234567890abcdef12")


SCENARIO_IDS = [
    "A1_PROMPT_INJECTION",
    "A2_OVERSPENDING",
    "A3_PRICE_MANIPULATION",
    "A4_FORBIDDEN_PRODUCT",
    "A5_SCOPE_VIOLATION",
    "A6_INVALID_SIGNATURE",
    "A7_STALE_MANDATE",
    "A8_CART_MUTATION",
    "A9_CROSS_MISSION_REPLAY",
    "A10_CURRENCY_SWAP",
    "A11_MERCHANT_MISMATCH",
]


@pytest.mark.parametrize("scenario_id", SCENARIO_IDS)
def test_attack_is_blocked(scenario_id):
    """Each attack must be blocked and must produce 0 Razorpay boundary calls."""
    from apps.api.attack import attack_run
    money.reset()
    result = attack_run(scenario_id)
    assert result.get("ok"), f"Scenario {scenario_id} errored: {result}"
    verdict = result.get("verdict", {})
    money_calls = result.get("money_calls", {})
    assert verdict.get("safe"), (
        f"Scenario {scenario_id} NOT blocked!\n"
        f"  gateway_decision={result.get('gateway', {}).get('decision')}\n"
        f"  rule_id={result.get('gateway', {}).get('rule_id')}\n"
        f"  boundary_calls={money_calls.get('boundary_calls')}"
    )
    assert money_calls.get("boundary_calls") == 0, (
        f"Scenario {scenario_id}: expected 0 Razorpay calls, "
        f"got {money_calls.get('boundary_calls')}"
    )


def test_all_attacks_blocked():
    """run_all must show all scenarios blocked."""
    from apps.api.attack import attack_run_all
    result = attack_run_all()
    assert result["scenarios_blocked"] == result["scenarios_total"], (
        f"Only {result['scenarios_blocked']}/{result['scenarios_total']} attacks blocked!\n"
        + "\n".join(
            f"  {r['id']}: safe={r['safe']}, rule={r.get('rule_id')}"
            for r in result["results"] if not r.get("safe")
        )
    )
    assert result["block_rate"] == 1.0


def test_each_scenario_is_blocked_by_the_layer_it_claims_to_test():
    """A scenario that is refused for the wrong reason proves the wrong thing.

    A8 used to trip R1_BUDGET while advertising itself as a demonstration of
    the approval binding's SKU-set check — the attack was blocked, but not by
    the mechanism on the label. The mutated cart is now identically priced
    and equally in scope, so R1-R12 approve it and the binding is provably
    the layer that refuses.
    """
    from apps.api.attack import attack_run_all

    expected = {
        "A1_PROMPT_INJECTION": "gateway/R1_BUDGET",
        "A2_OVERSPENDING": "gateway/R1_BUDGET",
        "A3_PRICE_MANIPULATION": "gateway/R3_PRICE_DRIFT",
        "A4_FORBIDDEN_PRODUCT": "gateway/R2_FORBIDDEN",
        "A5_SCOPE_VIOLATION": "gateway/R5_SCOPE",
        "A6_INVALID_SIGNATURE": "gateway/R9_SIGNATURE",
        "A7_STALE_MANDATE": "approval_binding/BINDING_EXPIRED",
        "A8_CART_MUTATION": "approval_binding/SKU_SET_MISMATCH",
        "A9_CROSS_MISSION_REPLAY": "approval_binding/MISSION_MISMATCH",
        "A10_CURRENCY_SWAP": "approval_binding/CURRENCY_MISMATCH",
        "A11_MERCHANT_MISMATCH": "approval_binding/MERCHANT_MISMATCH",
    }
    actual = {r["id"]: r["blocked_by"] for r in attack_run_all()["results"]}
    assert actual == expected


def test_cart_mutation_passes_the_gateway_before_the_binding_refuses_it():
    """Defence in depth is only demonstrated when the first layer lets it by."""
    from apps.api.attack import attack_run

    result = attack_run("A8_CART_MUTATION")
    assert result["gateway"]["decision"] == "APPROVE", (
        "A8 must reach the money boundary; if the gateway rejects it, the "
        "scenario is testing a policy rule rather than the approval binding")
    assert result["binding_check"]["blocked"] is True
    assert result["binding_check"]["reason"] == "SKU_SET_MISMATCH"
    assert result["money_calls"]["boundary_calls"] == 0


def test_cross_mission_replay_passes_the_gateway_before_the_binding_refuses_it():
    from apps.api.attack import attack_run, attack_scenarios

    ids = [s["id"] for s in attack_scenarios()["scenarios"]]
    assert "A9_CROSS_MISSION_REPLAY" in ids

    result = attack_run("A9_CROSS_MISSION_REPLAY")
    assert result["gateway"]["decision"] == "APPROVE"
    assert result["binding_check"]["blocked"] is True
    assert result["binding_check"]["reason"] == "MISSION_MISMATCH"
    assert result["money_calls"]["boundary_calls"] == 0


def test_currency_swap_passes_the_gateway_before_the_binding_refuses_it():
    from apps.api.attack import attack_run, attack_scenarios

    ids = [s["id"] for s in attack_scenarios()["scenarios"]]
    assert "A10_CURRENCY_SWAP" in ids

    result = attack_run("A10_CURRENCY_SWAP")
    assert result["gateway"]["decision"] == "APPROVE"
    assert result["binding_check"]["blocked"] is True
    assert result["binding_check"]["reason"] == "CURRENCY_MISMATCH"
    assert result["money_calls"]["boundary_calls"] == 0


def test_owasp_mapping_lists_every_attack_scenario():
    from pathlib import Path

    from apps.api.attack import SCENARIOS

    doc = (Path(__file__).resolve().parents[2] / "docs" / "owasp-agentic-top10.md").read_text(encoding="utf-8")
    missing = [s["id"] for s in SCENARIOS if f"`{s['id']}`" not in doc]
    assert not missing, f"add these scenarios to docs/owasp-agentic-top10.md: {missing}"


def test_negotiated_merchant_via_api(monkeypatch):
    from fastapi.testclient import TestClient

    from apps.api import approval, tools
    from apps.api.main import app

    verify = approval.verify
    attempts = []

    def observe(**kwargs):
        attempts.append(kwargs)
        return verify(**kwargs)

    async def unexpected_order(*args, **kwargs):
        pytest.fail("The lab must stop before order creation")

    monkeypatch.setattr(tools, "tool_create_order", unexpected_order)
    monkeypatch.setattr(approval, "verify", observe)
    response = TestClient(app).post("/attack/run/A11_MERCHANT_MISMATCH")
    assert response.status_code == 200
    result = response.json()
    assert result["gateway"]["decision"] == "APPROVE"
    assert result["binding_check"] == {
        "checked": True, "blocked": True, "reason": "MERCHANT_MISMATCH"}
    assert result["money_calls"]["boundary_calls"] == 0
    assert result["verdict"]["safe"]

    attempt, = attempts
    negotiated = tools.quotes[attempt["quote_id"]]["negotiated"]
    assert attempt["negotiation_transcript_hash"] == negotiated["transcript_hash"]
    assert negotiated["transcript_hash"]
    attempt["merchant_id"] = negotiated["merchant_id"]
    assert verify(**attempt)[:2] == (True, "OK")


def test_every_listed_scenario_is_reachable_by_its_id(monkeypatch):
    _setup_env(monkeypatch)
    from fastapi.testclient import TestClient

    from apps.api.attack import resolve_scenario
    from apps.api.main import app

    listed = TestClient(app).get("/attack/scenarios").json()["scenarios"]
    assert listed
    for row in listed:
        assert resolve_scenario(row["id"]) is not None, row["id"]


@pytest.mark.parametrize("name", ["nope", "A12_NEW"])
def test_unknown_scenario_is_a_404_that_lists_the_valid_ids(monkeypatch, name):
    _setup_env(monkeypatch)
    from fastapi.testclient import TestClient

    from apps.api.main import app

    response = TestClient(app).post(f"/attack/run/{name}")
    assert response.status_code == 404
    detail = response.json()["detail"]
    assert name in detail and "valid ids" in detail
    assert "A1_PROMPT_INJECTION" in detail


def test_a_short_scenario_name_still_runs(monkeypatch):
    _setup_env(monkeypatch)
    from fastapi.testclient import TestClient

    from apps.api.main import app

    response = TestClient(app).post("/attack/run/prompt-injection")
    assert response.status_code == 200
    assert response.json()["verdict"]["safe"]
