"""A proposal with no items is rejected by the gateway itself (issue #38).

The MCP tool already refuses an empty basket, but other callers of evaluate()
must not get an APPROVE for nothing either (AGENTS.md invariant 6: fail closed).
"""
import time

from apps.api.gateway.engine import evaluate
from apps.api.gateway.types import Decision, Mission, Proposal, ProposalItem

CATALOG = {"SKU-2": {"price_paise": 5000, "category": "books",
                     "floor_paise": 4000, "ceiling_paise": 6000}}


def _mission():
    return Mission(mission_id="m1", intent="buy a book", budget_paise=50000, upsell_cap=1.3,
                   allowed_categories=("books",), forbidden_categories=(),
                   expires_at=int(time.time()) + 3600, signature="sig")


def _evaluate(items):
    return evaluate(mission=_mission(), proposal=Proposal(mission_id="m1", items=items),
                    catalog=CATALOG, verify_fn=lambda blob, sig: True)


def test_empty_proposal_is_rejected():
    v = _evaluate(())
    assert v.decision == Decision.REJECT
    assert v.rule_id == "INPUT_MISSING"
    assert "no items" in v.reason


def test_one_item_proposal_is_still_approved():
    v = _evaluate((ProposalItem(sku="SKU-2", qty=1, price_paise=5000),))
    assert v.decision == Decision.APPROVE, v
