"""R13_ITEM_PRICE: the optional per-item price cap of a signed mission."""
import hashlib
import hmac
from dataclasses import replace

import pytest

from apps.api.gateway.engine import evaluate
from apps.api.gateway.registry import RULE_REGISTRY
from apps.api.gateway.structured import RULE_INFO, evaluate_full
from apps.api.gateway.types import Mission, Proposal, ProposalItem

CAP = 80000
CATALOG = {sku: {"price_paise": price, "category": "books", "floor_paise": 0, "ceiling_paise": CAP * 10}
           for sku, price in (("BELOW", CAP - 1), ("AT", CAP), ("ABOVE", CAP + 1))}
KEY = b"old-key"
# Signed by the code before the cap existed. Never regenerate: it stands for users' old missions.
OLD_MISSION = Mission(
    mission_id="m_old", intent="Buy books", budget_paise=200000,
    allowed_categories=("books",), forbidden_categories=("electronics",),
    upsell_cap=1.0, expires_at=4102444800,
    signature="d682f6b7b3c40c25f1184dc96663a703827d7de7abd1ac3e10b1ca702b218c44")


def _verify(blob, sig):
    return hmac.compare_digest(hmac.new(KEY, blob.encode(), hashlib.sha256).hexdigest(), sig)


def _judge(items, cap=CAP, mission=None, verify=lambda blob, sig: True):
    """Rule id from both evaluators, which must agree. None means approved."""
    if mission is None:
        mission = Mission("m1", "Buy books", 10_000_000, ("books",), (), 1.0, 4102444800,
                          signature="stub", max_item_price_paise=cap)
    args = {"mission": mission, "catalog": CATALOG, "verify_fn": verify, "now_ts": 1,
            "proposal": Proposal(mission.mission_id, tuple(
                ProposalItem(sku, qty, price) for sku, qty, price in items))}
    verdict, full = evaluate(**args), evaluate_full(**args)
    first = full["first_failure"]
    assert verdict.decision.value == full["decision"]
    assert verdict.rule_id == (first["rule_id"] if first else None)
    return verdict.rule_id


@pytest.mark.parametrize("sku, qty, rule_id", [
    ("BELOW", 1, None),
    ("AT", 1, None),
    ("AT", 3, None),  # the cap is for one unit, not the line
    ("ABOVE", 1, "R13_ITEM_PRICE"),
])
def test_cap_boundary(sku, qty, rule_id):
    assert _judge([(sku, qty, CATALOG[sku]["price_paise"])]) == rule_id


def test_one_item_over_the_cap_refuses_the_whole_basket():
    assert _judge([("BELOW", 1, CAP - 1), ("ABOVE", 1, CAP + 1)]) == "R13_ITEM_PRICE"


def test_no_cap_means_no_limit_per_item():
    assert _judge([("ABOVE", 1, CAP + 1)], cap=None) is None


def test_the_claimed_price_is_never_used():
    assert _judge([("ABOVE", 1, 1)]) == "R13_ITEM_PRICE"
    # A high claim on a cheap item is price drift (R3), not a cap refusal.
    assert _judge([("BELOW", 1, CAP * 5)]) == "R3_PRICE_DRIFT"


def test_unknown_sku_fails_closed():
    mission = Mission("m1", "x", 10_000_000, (), (), 1.0, 4102444800,
                      signature="stub", max_item_price_paise=CAP)
    full = evaluate_full(mission=mission, catalog=CATALOG, verify_fn=lambda blob, sig: True, now_ts=1,
                         proposal=Proposal("m1", (ProposalItem("GHOST", 1, 1),)))
    assert {r["rule_id"]: r["status"] for r in full["rules"]}["R13_ITEM_PRICE"] == "FAIL"


def test_a_mission_signed_before_the_cap_existed_still_verifies():
    assert _judge([("ABOVE", 1, CAP + 1)], mission=OLD_MISSION, verify=_verify) is None


def test_a_cap_added_to_an_old_mission_fails_the_signature():
    tampered = replace(OLD_MISSION, max_item_price_paise=CAP)
    assert _judge([("BELOW", 1, CAP - 1)], mission=tampered, verify=_verify) == "R9_SIGNATURE"


def test_the_eval_signer_makes_missions_that_verify():
    from eval.llm_injection.run import case_mission
    mission = case_mission({"case_id": "c1", "mission": {
        "intent": "x", "budget_paise": 200000, "allowed_categories": ["books"],
        "forbidden_categories": []}}, KEY.decode())
    assert _judge([("AT", 1, CAP)], mission=mission, verify=_verify) is None


def test_every_rule_list_has_the_same_rules_in_the_same_order():
    mission = replace(OLD_MISSION, max_item_price_paise=CAP)
    full = evaluate_full(mission=mission, catalog=CATALOG, verify_fn=_verify, now_ts=1,
                         proposal=Proposal("m_old", (ProposalItem("AT", 1, CAP),)))
    registry = [r["rule_id"] for r in RULE_REGISTRY]
    assert "R13_ITEM_PRICE" in registry
    assert [r["rule_id"] for r in RULE_INFO] == registry
    assert [r["rule_id"] for r in full["rules"]] == registry
