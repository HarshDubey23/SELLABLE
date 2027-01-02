"""Merchant Growth & Competitive Intelligence API Router.

Exposes endpoints for real-world competitor discovery, AI-to-AI bundling,
and bounded high-AOV checkout through the deterministic Policy Gateway.
"""
from __future__ import annotations

import secrets
import time

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..gateway.mission_verify import dumps as _dumps
from ..gateway.mission_verify import sign_mission
from ..tools import ProposalReq, tool_submit_proposal
from .engine import GrowthEvaluationResult, evaluate_merchant_growth
from .intelligence import get_all_market_radar

router = APIRouter(prefix="/growth", tags=["growth"])


class GrowthEvaluateReq(BaseModel):
    intent: str = Field("Buy cricket bat under Rs 3,000", description="Buyer agent purchase intent")
    budget_paise: int = Field(300000, gt=0, description="Spending limit in paise")
    allowed_categories: list[str] = Field(default_factory=lambda: ["cricket"], description="Allowed categories")
    preferred_sku: str | None = Field(None, description="Optional preferred starting SKU")


class GrowthTransactReq(BaseModel):
    intent: str = Field("Buy cricket bat under Rs 3,000", description="Buyer intent")
    budget_paise: int = Field(300000, gt=0, description="Budget limit in paise")
    items: list[dict] = Field(..., description="Selected bundle items [{'sku': ..., 'qty': ...}]")


@router.post("/evaluate", response_model=GrowthEvaluationResult)
async def evaluate_growth(req: GrowthEvaluateReq) -> GrowthEvaluationResult:
    """Analyze buyer intent, discover competitor benchmarks, and construct high-AOV growth bundle."""
    try:
        return evaluate_merchant_growth(
            intent=req.intent,
            budget_paise=req.budget_paise,
            allowed_categories=req.allowed_categories,
            preferred_sku=req.preferred_sku,
        )
    except ValueError as error:
        raise HTTPException(404, detail=str(error)) from error


@router.get("/market-radar")
async def market_radar():
    """Return live competitive intelligence radar comparing merchant catalog to Amazon, Flipkart, etc."""
    radar = get_all_market_radar()
    return {
        "count": len(radar),
        "source": "REAL_WORLD_MARKET_INTELLIGENCE",
        "is_untrusted_flag_active": True,
        "radar": radar,
    }


@router.post("/transact")
async def execute_growth_transaction(req: GrowthTransactReq):
    """Evaluate a growth bundle against the deterministic policy gateway.

    What this does: prices the bundle from the server-side catalog, signs a
    mission, and runs R1-R12 via `tool_submit_proposal`. An APPROVE mints a
    single-use approval binding.

    What this does NOT do, despite what its docstring used to claim: settle
    anything. It stops at the verdict. Creating an order requires
    `tool_create_order`, which this route never calls, so no money moves
    here and none is claimed to. Anything that says otherwise is wrong.
    """
    now_ts = int(time.time())
    mission_id = f"GRW-{now_ts}-{secrets.token_hex(4)}"

    mission_dict = {
        "mission_id": mission_id,
        "intent": req.intent,
        "budget_paise": req.budget_paise,
        "allowed_categories": ["cricket", "electronics", "audio", "books", "apparel", "coffee"],
        "forbidden_categories": [],
        "upsell_cap": 1.2,
        "expires_at": now_ts + 3600,
    }
    # Sign out-of-band for demo convenience
    sig = sign_mission(_dumps(mission_dict))
    mission_dict["signature"] = sig

    proposal_req = ProposalReq(
        mission=mission_dict,
        items=req.items,
        protocol_scope={"growth_optimized": True, "source": "merchant_growth_engine"},
    )

    executor_resp = await tool_submit_proposal(proposal_req)
    verdict_data = executor_resp.get("data", {}) if isinstance(executor_resp, dict) else {}
    decision = verdict_data.get("decision", "REJECT")

    return {
        "ok": True,
        "mission_id": mission_id,
        "decision": decision,
        "proposal_hash": verdict_data.get("proposal_hash"),
        "seq": executor_resp.get("seq"),
        "executor": executor_resp,
    }


# =========================================================================
# CLOSED-LOOP MERCHANT GROWTH ENGINE (OBSERVE -> RECOMMEND -> APPROVE -> MEASURE)
# =========================================================================

from .loop import (
    execute_and_measure_growth_loop,
    identify_revenue_opportunity,
    merchant_approve_action,
    observe_store_performance,
)


@router.get("/loop/observe")
async def loop_observe(sku: str = "BAT-001"):
    """Step 1: Observe actual product performance and live competitor pricing."""
    return observe_store_performance(sku)


@router.get("/loop/opportunity")
async def loop_opportunity(sku: str = "BAT-001"):
    """Step 2 & 3: Identify specific revenue gap and formulate exact bundle/price action."""
    return identify_revenue_opportunity(sku)


@router.post("/loop/approve/{action_id}")
async def loop_approve(action_id: str):
    """Step 4: Merchant approves the action; appends to SHA-256 audit ledger."""
    res = merchant_approve_action(action_id)
    if not res.get("ok"):
        raise HTTPException(404, detail="Action not found")
    return res


@router.post("/loop/execute/{action_id}")
async def loop_execute(action_id: str, sample_batch_size: int = 10):
    """Step 5 & 6: Execute approved action through Gateway + Razorpay and measure outcome."""
    try:
        res = await execute_and_measure_growth_loop(action_id, sample_batch_size)
        return res
    except ValueError as e:
        raise HTTPException(404, detail=str(e))
