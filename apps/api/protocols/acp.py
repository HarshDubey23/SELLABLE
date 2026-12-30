"""ACP checkout session adapter: create, update, complete, cancel.

Targets the Agentic Commerce Protocol, version 2026-04-17. Session responses
follow `CheckoutSession` in that version's JSON Schema and refusals follow
`Error`. What SELLABLE adds (the gateway's answer, the execution id) travels
in the schema's open `metadata` object.

ADAPTER INVARIANTS (enforced by tests/invariants/test_protocol_adapter_invariants.py):
  - MUST NOT import apps.api.gateway (translate; never decide)
  - MUST NOT construct verdicts (the executor's response passes through)
  - MUST NOT contain rule logic (all money decisions remain in the gateway)

ACP line items use {id, quantity}; sellable uses {sku, qty}. The session must
embed a signed sellable mission — protocol auth rides the mission HMAC
(R9), the same trust anchor as native traffic.

A session moves through these statuses, all defined by the ACP schema:

    not_ready_for_payment <-> ready_for_payment     create / update
    ready_for_payment     ->  complete_in_progress  complete claims the session
    complete_in_progress  ->  completed             the order was created
    either of the first two -> canceled             cancel

Every change is one conditional UPDATE, so two requests can never both win.
An unknown payment result leaves the session in complete_in_progress.
"""
from __future__ import annotations

import json
import secrets
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field

from .. import execution as ex
from ..deps import require_api_key
from ..store import db as store
from ..tools import (
    CreateOrderReq,
    ProposalReq,
    QuoteReq,
    tool_create_order,
    tool_quote,
    tool_submit_proposal,
)

ACP_VERSION = "2026-04-17"

READY = "ready_for_payment"
NOT_READY = "not_ready_for_payment"
IN_PROGRESS = "complete_in_progress"
COMPLETED = "completed"
CANCELED = "canceled"


def _error_body(status_code: int, detail: Any) -> dict:
    """Flatten a refusal into the ACP `Error` object."""
    if not isinstance(detail, dict):
        detail = {"message": str(detail)}
    elif isinstance(detail.get("error"), dict):
        detail = detail["error"]
    code = detail.get("error_code") or detail.get("code") or "invalid"
    kind = "processing_error" if status_code >= 500 else "invalid_request"
    if status_code == 503:
        kind = "service_unavailable"
    message = detail.get("message") or detail.get("detail") or code
    return {"type": kind, "code": code, "message": message}


class ACPRoute(APIRoute):
    """Answer refusals as an ACP `Error` instead of FastAPI's {"detail": ...}."""

    def get_route_handler(self) -> Callable:
        handler = super().get_route_handler()

        async def acp_handler(request: Request):
            try:
                return await handler(request)
            except RequestValidationError as exc:
                first = exc.errors()[0]
                where = ".".join(str(part) for part in first["loc"])
                status, detail = 422, f"{where}: {first['msg']}"
            except HTTPException as exc:
                status, detail = exc.status_code, exc.detail
            return JSONResponse(_error_body(status, detail), status_code=status)

        return acp_handler


router = APIRouter(prefix="/protocol/acp", tags=["protocols"], route_class=ACPRoute)


class ACPLineItem(BaseModel):
    id: str = Field(..., description="ACP item id; mapped to sellable sku")
    quantity: int = Field(1, ge=1, description="ACP quantity; mapped to sellable qty")


class ACPSessionReq(BaseModel):
    mission: dict                          # signed sellable mission (R9 anchor)
    line_items: list[ACPLineItem]
    protocol_scope: dict | None = None     # optional protocol artifacts (R12)


class ACPUpdateReq(BaseModel):
    line_items: list[ACPLineItem] | None = None  # None keeps the basket


class ACPCompleteReq(BaseModel):
    intent_mandate: dict | None = None     # user-signed, checked by the executor
    cart_mandate: dict | None = None


def _translate(line_items: list[ACPLineItem]) -> list[dict]:
    return [{"sku": li.id, "qty": li.quantity} for li in line_items]


async def _check_basket(mission: dict, items: list[dict],
                        protocol_scope: dict | None) -> dict:
    """Price one basket and send it to the gateway. Create and update share this.

    Returns the session columns that depend on the basket.
    """
    if not items:
        raise HTTPException(
            400, detail="an ACP checkout session needs at least one line item")
    quote = await tool_quote(QuoteReq(
        mission_id=str(mission.get("mission_id", "")), items=items))
    executor = await tool_submit_proposal(ProposalReq(
        mission=mission, items=items, protocol_scope=protocol_scope))
    approved = executor["data"]["decision"] == "APPROVE"
    return {
        "status": READY if approved else NOT_READY,
        "approve_seq": executor["seq"],
        "executor_json": json.dumps(executor),
        "quote_json": json.dumps(quote),
    }


def _load(session_id: str) -> dict:
    session = store.query_one(
        "SELECT * FROM acp_sessions WHERE session_id = ?", (session_id,))
    if session is None:
        raise HTTPException(404, detail={
            "code": "not_found", "message": f"no checkout session {session_id}"})
    return session


def _move(session: dict, from_status: str, to_status: str) -> bool:
    """Change the status only if nobody changed the session since we read it."""
    return store.execute_rowcount(
        "UPDATE acp_sessions SET status = ?, updated_at = ? "
        "WHERE session_id = ? AND status = ? AND approve_seq = ?",
        (to_status, int(time.time()), session["session_id"], from_status,
         session["approve_seq"])) == 1


def _refuse(session_id: str, action: str, status_code: int = 409) -> HTTPException:
    status = _load(session_id)["status"]
    return HTTPException(status_code, detail={
        "code": "session_conflict",
        "message": f"cannot {action} this session now; its status is {status}"})


def _total(amount_paise: int) -> list[dict]:
    return [{"type": "total", "display_text": "Total", "amount": amount_paise}]


def _message(kind: str, content: str, **extra: str) -> dict:
    return {"type": kind, "content_type": "plain", "content": content, **extra}


def _session_body(session_id: str) -> dict:
    """The stored session as an ACP `CheckoutSession`."""
    session = _load(session_id)
    quote = json.loads(session["quote_json"])
    executor = json.loads(session["executor_json"])
    metadata = {
        "translated_items": [
            {"sku": i["sku"], "qty": i["qty"]} for i in quote["items"]],
        "executor": executor,
    }
    messages = []
    if session["status"] == NOT_READY:
        messages = [_message("error", executor["data"]["reason"], code="invalid",
                             resolution="recoverable")]
    elif session["status"] == IN_PROGRESS:
        metadata["execution_id"] = _execution_id(session)
        messages = [_message("info", "The payment result is not known yet. "
                                     "Do not pay for this basket again.")]
    return {
        "id": session_id,
        "protocol": {"version": ACP_VERSION},
        "status": session["status"],
        "currency": "inr",
        "line_items": [
            {"id": f"li_{n}", "item": {"id": i["sku"]}, "name": i["name"],
             "quantity": i["qty"], "unit_amount": i["unit_price_paise"],
             "totals": _total(i["line_total_paise"])}
            for n, i in enumerate(quote["items"], 1)],
        "totals": _total(quote["total_paise"]),
        "quote_id": quote["quote_id"],
        "quote_expires_at": datetime.fromtimestamp(
            quote["expires_at"], UTC).isoformat(),
        "fulfillment_options": [],
        "messages": messages,
        "links": [],
        "capabilities": {},
        "metadata": metadata,
    }


def _execution_id(session: dict) -> str:
    """The id tool_create_order gives this session's payment attempt."""
    return ex.derive_execution_id(
        str(json.loads(session["mission_json"])["mission_id"]),
        json.loads(session["executor_json"])["data"]["proposal_hash"],
        session["approve_seq"])


@router.post("/checkout_sessions", status_code=201,
             dependencies=[Depends(require_api_key)])
async def create_checkout_session(req: ACPSessionReq) -> dict:
    """Open a session: run the canonical executor and store its answer.

    The verdict in the response is produced by the gateway — this adapter
    never decides; it only reshapes the request.
    """
    basket = await _check_basket(
        req.mission, _translate(req.line_items), req.protocol_scope)
    session_id = f"cs_{secrets.token_hex(16)}"
    now = int(time.time())
    store.execute(
        "INSERT INTO acp_sessions (session_id, status, mission_json, "
        "protocol_scope_json, approve_seq, executor_json, quote_json, "
        "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (session_id, basket["status"], json.dumps(req.mission),
         json.dumps(req.protocol_scope), basket["approve_seq"],
         basket["executor_json"], basket["quote_json"], now, now))
    return _session_body(session_id)


@router.post("/checkout_sessions/{session_id}",
             dependencies=[Depends(require_api_key)])
async def update_checkout_session(session_id: str, req: ACPUpdateReq) -> dict:
    """Replace the basket and run the gateway again.

    The mission and protocol scope stay the ones the session was created
    with. The new approval and quote replace the old pair, so only the
    latest basket can be completed. Without line_items the basket stays the
    same and only the approval and the quote are renewed.
    """
    session = _load(session_id)
    if session["status"] not in (READY, NOT_READY):
        raise _refuse(session_id, "update")
    if req.line_items is None:
        items = [{"sku": i["sku"], "qty": i["qty"]}
                 for i in json.loads(session["quote_json"])["items"]]
    else:
        items = _translate(req.line_items)
    basket = await _check_basket(json.loads(session["mission_json"]), items,
                                 json.loads(session["protocol_scope_json"]))
    # A complete or cancel may have won while the gateway was running.
    changed = store.execute_rowcount(
        "UPDATE acp_sessions SET status = ?, approve_seq = ?, "
        "executor_json = ?, quote_json = ?, updated_at = ? "
        "WHERE session_id = ? AND status = ? AND approve_seq = ?",
        (basket["status"], basket["approve_seq"], basket["executor_json"],
         basket["quote_json"], int(time.time()),
         session_id, session["status"], session["approve_seq"]))
    if changed != 1:
        raise _refuse(session_id, "update")
    return _session_body(session_id)


@router.post("/checkout_sessions/{session_id}/complete",
             dependencies=[Depends(require_api_key)])
async def complete_checkout_session(session_id: str, req: ACPCompleteReq,
                                    request: Request):
    """Place the order for the stored basket, at most once.

    The session is claimed before tool_create_order runs, so a second
    complete is refused while the first is running, after it succeeded and
    while its result is unknown.
    """
    session = _load(session_id)
    if not _move(session, READY, IN_PROGRESS):
        raise _refuse(session_id, "complete")
    try:
        order = await tool_create_order(
            CreateOrderReq(
                quote_id=json.loads(session["quote_json"])["quote_id"],
                proposal_hash=json.loads(
                    session["executor_json"])["data"]["proposal_hash"],
                approve_seq=session["approve_seq"],
                intent_mandate=req.intent_mandate,
                cart_mandate=req.cart_mandate),
            # Called in-process, so FastAPI does not fill the header defaults.
            x_idempotency_key=f"{session_id}_{session['approve_seq']}",
            x_sellable_fault="")
    except HTTPException:
        # Ask the durable execution record what happened; never guess.
        execution = ex.get(_execution_id(session))
        state = execution["state"] if execution else None
        if state in (ex.REMOTE_ATTEMPTED, ex.RECONCILIATION_REQUIRED):
            return JSONResponse(_session_body(session_id), status_code=202)
        # A failed payment used up the approval, so the client must update
        # first. Any other refusal paid nothing and can be corrected.
        _move(session, IN_PROGRESS, NOT_READY if state == ex.FAILED else READY)
        raise
    _move(session, IN_PROGRESS, COMPLETED)
    return {
        **_session_body(session_id),
        "order": {
            "id": order["order_id"],
            "checkout_session_id": session_id,
            "permalink_url": str(request.base_url).rstrip("/") + order["checkout_url"],
            "status": order["status"],
        },
    }


@router.post("/checkout_sessions/{session_id}/cancel",
             dependencies=[Depends(require_api_key)])
async def cancel_checkout_session(session_id: str) -> dict:
    """Close the session so it can never be completed.

    The approval itself is not touched: nothing can reach it through this
    session any more, and it expires unused.
    """
    session = _load(session_id)
    if session["status"] not in (READY, NOT_READY) or not _move(
            session, session["status"], CANCELED):
        raise _refuse(session_id, "cancel", status_code=405)
    return _session_body(session_id)
