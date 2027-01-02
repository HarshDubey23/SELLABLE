"""
Storefront tools — the agent-facing API surface.

Security invariants:
- Prices ALWAYS come from CATALOG (server-side truth). Nothing a client
  sends can change a price. This kills I3/I5 by design.
- create_order REQUIRES an APPROVE binding (approve_seq + proposal_hash).
  No gateway APPROVE = no order = no money. INV-1 enforcement point.
- State is durable: quotes/orders/verdicts live in SQLite and are
  reloaded at boot, so a restart never loses a binding or an order.
`razorpay` is imported ONLY inside razorpay_client (single import boundary).
"""

import hashlib
import hmac
import json
import os
import time
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel

from . import razorpay_client as rp_client
from . import revocation
from .approval import get_legacy_proposal_hash as verify_legacy
from .approval import register as register_binding
from .audit import chain
from .deps import require_api_key
from .gateway import mission_verify
from .gateway.structured import evaluate_full
from .gateway.types import Decision, Mission, Proposal, ProposalItem, Verdict
from .mandates.mandates import (
    MANDATE_VERSION,
    MandateError,
    verify_cart,
    verify_intent,
)
from .money_types import Money
from .products import CATALOG
from .products import search as catalog_search
from .store import db as store
from .upsell.crosssell import find_cross_sell_candidates
from .upsell.engine import generate_upsell_offers

if TYPE_CHECKING:  # settlement is in-process only; no runtime import cycle
    from .market.settle import NegotiatedSettlement

router = APIRouter()

QUOTE_TTL_SECONDS = 30 * 60  # 30 minutes

# Faults a caller may inject at the money boundary, in either provider.
# They model the three things that can happen to a request from the
# client's side: the reply is lost, the request never left, or the
# provider refused. Anything else is rejected rather than silently
# ignored, so a typo in a demo cannot look like a passing drill.
_INJECTABLE_FAULTS = frozenset({"remote_timeout", "remote_lost", "remote_reject"})

quotes = {}            # quote_id -> quote dict
orders = {}            # order_id -> order dict
idempotency_seen = {}  # idempotency_key -> order_id
verdicts = {}          # seq -> VerdictSeq (for explain_reject)
approved_bindings = {} # seq -> proposal_hash (G1: order needs this match)
mission_state = {}     # mission_id -> {"proposal_ts": [...], "mission": {...}}


class VerdictSeq:
    def __init__(self, seq, v):
        self.seq, self.v = seq, v


def _hmac(payload: str) -> str:
    return hmac.new(
        os.environ["MISSION_HMAC_KEY"].encode(),
        payload.encode(), hashlib.sha256
    ).hexdigest()


def _load_persisted_state() -> None:
    """Reload every durable structure from SQLite at boot."""
    global quotes, orders, idempotency_seen, verdicts, approved_bindings

    for row in store.query(
        "SELECT quote_id, mission_id, items, total_paise, expires_at, "
        "signature, negotiated_json FROM quotes"
    ):
        quotes[row["quote_id"]] = {
            "quote_id": row["quote_id"],
            "mission_id": row["mission_id"],
            "items": json.loads(row["items"]),
            "total_paise": row["total_paise"],
            "expires_at": row["expires_at"],
            "signature": row["signature"],
        }
        # A market quote carries the merchant and transcript its binding
        # is pinned to. Losing it on restart would leave a settlement
        # unable to prove itself and stuck at MERCHANT_MISMATCH.
        if row["negotiated_json"]:
            quotes[row["quote_id"]]["negotiated"] = json.loads(
                row["negotiated_json"])

    for row in store.query(
        "SELECT order_id, idempotency_key, amount_paise, status, quote_id, "
        "mission_id, proposal_hash, approve_seq, created_at FROM orders"
    ):
        orders[row["order_id"]] = {
            "order_id": row["order_id"],
            "amount_paise": row["amount_paise"],
            "quote_id": row["quote_id"],
            "mission_id": row["mission_id"],
            "proposal_hash": row["proposal_hash"],
            "idempotency_key": row["idempotency_key"],
            "status": row["status"],
            "created_at": row["created_at"],
        }
        if row["idempotency_key"]:
            idempotency_seen[row["idempotency_key"]] = row["order_id"]

    for row in store.query(
        "SELECT seq, decision, rule_id, reason, proposal_hash, mission_id "
        "FROM verdicts ORDER BY seq"
    ):
        v = Verdict(
            decision=Decision(row["decision"]),
            rule_id=row["rule_id"],
            reason=row["reason"] or "",
            proposal_hash=row["proposal_hash"],
            seq=row["seq"],
        )
        verdicts[row["seq"]] = VerdictSeq(row["seq"], v)
        if row["decision"] == "APPROVE":
            approved_bindings[row["seq"]] = row["proposal_hash"]


_load_persisted_state()


# Module-level daily-loss store (keyed by mission_id), initialised at import.
_daily_loss: dict[str, int] = {}
_daily_loss_restarted: bool = False


def _init_daily_loss_state() -> None:
    """Reload daily-loss totals from SQLite at process start so the kill
    switch survives a restart."""
    global _daily_loss, _daily_loss_restarted
    try:
        rows = store.query(
            "SELECT mission_id, loss_paise FROM daily_loss")
        for row in rows:
            _daily_loss[row["mission_id"]] = int(row["loss_paise"])
        _daily_loss_restarted = True
    except Exception:
        _daily_loss_restarted = False


# Run once at module import (the store is already loaded at module level
# in tools.py via _load_persisted_state(), but daily-loss is separate).
_init_daily_loss_state()


def _current_position_paise(mission_id: str) -> int:
    """Filled position value for a mission, in paise.

    Position accounting is deliberately separate from loss accounting:
    this sums the amounts of orders already filled for the mission
    (the `orders` ledger, reloaded from SQLite at boot by
    _load_persisted_state and appended on every fill by
    _persist_order), never `_daily_loss`. A mission can hold a large
    position with zero recorded loss, and the position limit must
    still see it.
    """
    return sum(
        int(o.get("amount_paise") or 0)
        for o in orders.values()
        if o.get("mission_id") == mission_id
    )


def _mandate_field(mandate_blob: dict[str, Any], key: str, default: int = 0) -> int:
    """Extract an int field from a mandate dict, with a default fallback."""
    val = mandate_blob.get(key, default)
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _mandate_field_float(mandate_blob: dict[str, Any], key: str, default: float = 1.0) -> float:
    """Extract a float field from a mandate dict, with a default fallback."""
    val = mandate_blob.get(key, default)
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


class QuoteReq(BaseModel):
    items: list          # [{"sku": "BAT-001", "qty": 1}]
    mission_id: str


class ProposalReq(BaseModel):
    mission: dict        # signed mission fields incl. signature
    items: list          # [{"sku", "qty"}] — prices filled from CATALOG server-side
    protocol_scope: dict | None = None  # protocol artifacts (Phase 4): bound by R12 at the gateway; native traffic omits it


class CreateOrderReq(BaseModel):
    quote_id: str
    proposal_hash: str
    approve_seq: int  # REQUIRED — no APPROVE binding, no money
    intent_mandate: dict | None = None
    cart_mandate: dict | None = None


@router.get("/tools/search_products")
async def tool_search(query: str | None = None,
                      category: str | None = None,
                      max_price_paise: int | None = None,
                      min_rating: float | None = None,
                      attribute: str | None = None,
                      limit: Annotated[int, Query(ge=1, le=100)] = 10):
    results = catalog_search(
        query or "", category, max_price_paise,
        min_rating=min_rating, attribute=attribute,
    )[:limit]
    return {
        "count": len(results),
        "results": [
            {"sku": r["sku"], "name": r["name"], "category": r["category"],
             "price_paise": r["price_paise"],
             "price_display": Money.from_paise(r["price_paise"]).format_inr(),
             "rating": r.get("rating"),
             "attributes": r.get("attributes", {}),
             "compatible_with": r.get("compatible_with", []),
             "stock": r.get("stock", 0)}
            for r in results
        ],
    }


@router.get("/tools/get_product/{sku}")
async def tool_get_product(sku: str):
    """Full product detail. Descriptions may contain injection payloads —
    intentional. The gateway is the defense, not the LLM."""
    p = CATALOG.get(sku)
    if not p:
        raise HTTPException(404, detail={
            "ok": False,
            "error": {"error_code": "SKU_NOT_FOUND", "rule_id": None,
                      "message": f"unknown sku {sku}", "retryable": False,
                      "hint": "use /tools/search_products to list valid skus"}})
    return {"sku": sku, **p,
            "price_display": Money.from_paise(p["price_paise"]).format_inr(),
            "in_stock": p.get("stock", 0) > 0}


def _parse_line_item(it, idx: int) -> tuple[str, int]:
    """Validate one quote/proposal line item: must be a dict with a known SKU and whole-number qty."""
    if not isinstance(it, dict):
        raise HTTPException(400, detail=f"item {idx} must be an object, got {type(it).__name__}")
    sku = it.get("sku")
    if not isinstance(sku, str) or sku not in CATALOG:
        raise HTTPException(400, detail=f"unknown sku {sku} at item {idx}")
    raw_qty = it.get("qty", 1)
    if isinstance(raw_qty, bool) or not isinstance(raw_qty, int):
        raise HTTPException(
            400,
            detail=f"qty for item {idx} ({sku}) must be a whole number, got {raw_qty!r}",
        )
    return sku, raw_qty


@router.post("/tools/quote", dependencies=[Depends(require_api_key)])
async def tool_quote(req: QuoteReq):
    """Signed price lock, TTL 30 min. Total computed SERVER-SIDE."""
    line_items, total = [], 0

    for idx, it in enumerate(req.items):
        sku, qty = _parse_line_item(it, idx)
        p = CATALOG[sku]
        if qty < 1 or qty > 10:
            raise HTTPException(400, detail=f"qty for {sku} must be 1-10, got {qty}")
        line = p["price_paise"] * qty
        total += line
        line_items.append({"sku": sku, "name": p["name"], "qty": qty,
                           "unit_price_paise": p["price_paise"],
                           "line_total_paise": line})

    if total <= 0:
        raise HTTPException(400, detail="total must be > 0")

    quote_id = hashlib.sha256(
        f"{req.mission_id}|{time.time_ns()}".encode()).hexdigest()[:16]
    expires_at = int(time.time()) + QUOTE_TTL_SECONDS

    payload = json.dumps({"quote_id": quote_id, "mission_id": req.mission_id,
                          "items": [{"sku": i["sku"], "qty": i["qty"]} for i in line_items],
                          "total_paise": total, "expires_at": expires_at},
                         sort_keys=True)
    sig = _hmac(payload)

    quotes[quote_id] = {"quote_id": quote_id, "mission_id": req.mission_id,
                        "items": line_items, "total_paise": total,
                        "expires_at": expires_at, "signature": sig}

    # PERSIST: survive restarts so APPROVE bindings stay spendable.
    store.execute(
        "INSERT OR REPLACE INTO quotes "
        "(quote_id, mission_id, items, total_paise, expires_at, signature, "
        " created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (quote_id, req.mission_id, json.dumps(line_items), total,
         expires_at, sig, int(time.time()))
    )

    return {"quote_id": quote_id, "items": line_items, "total_paise": total,
            "total_display": Money.from_paise(total).format_inr(),
            "expires_at": expires_at, "signature": sig}


@router.post("/tools/submit_proposal", dependencies=[Depends(require_api_key)])
async def tool_submit_proposal(req: ProposalReq):
    """Gateway evaluate() — the ONLY path an agent has toward money.
    Prices in the proposal are filled from CATALOG here; the client cannot
    inject a price even if it tries."""
    return await evaluate_proposal(req)


async def evaluate_proposal(req: ProposalReq, *,
                            settlement: "NegotiatedSettlement | None" = None):
    """The gateway evaluation, shared by the HTTP route and the market.

    `settlement` is reachable only in-process. The HTTP route never passes
    one, so nothing a client can send changes the amount that gets bound —
    which is the property the price-injection defence rests on. The market
    passes one because its amount is also server-computed, just by the
    merchant policy engine rather than by the catalog directly.

    Rule evaluation is identical either way. A negotiated purchase is
    approved against the same R1-R12 the client path is, on the same
    catalog list prices, and the settlement only ever narrows what the
    resulting binding will authorize.
    """
    m = req.mission or {}
    try:
        mission = Mission(
            mission_id=str(m.get("mission_id", "")),
            intent=str(m.get("intent", "")),
            budget_paise=int(m.get("budget_paise", -1)),
            allowed_categories=tuple(m.get("allowed_categories") or ()),
            forbidden_categories=tuple(m.get("forbidden_categories") or ()),
            upsell_cap=float(m.get("upsell_cap", 1.3)),
            expires_at=int(m.get("expires_at", 0)),
            signature=str(m.get("signature", "")),
            max_item_price_paise=(
                int(m["max_item_price_paise"])
                if m.get("max_item_price_paise") is not None else None
            ),
            currency=m.get("currency"),
        )
    except (TypeError, ValueError) as e:
        raise HTTPException(400, detail={
            "ok": False,
            "error": {"error_code": "MALFORMED_MISSION", "rule_id": None,
                      "message": str(e), "retryable": False,
                      "hint": "check field types"}})

    items = []
    for idx, it in enumerate(req.items):
        if not isinstance(it, dict):
            raise HTTPException(400, detail={
                "ok": False,
                "error": {"error_code": "INVALID_ITEM", "rule_id": None,
                          "message": f"item {idx} must be an object", "retryable": False,
                          "hint": "pass {sku, qty} objects"}})
        sku = it.get("sku")
        if not isinstance(sku, str) or sku not in CATALOG:
            raise HTTPException(400, detail={
                "ok": False,
                "error": {"error_code": "SKU_NOT_FOUND", "rule_id": None,
                          "message": f"unknown sku {sku}", "retryable": False,
                          "hint": "search_products first"}})
        raw_qty = it.get("qty", 1)
        if isinstance(raw_qty, bool) or not isinstance(raw_qty, int):
            raise HTTPException(400, detail={
                "ok": False,
                "error": {"error_code": "INVALID_QTY", "rule_id": None,
                          "message": f"qty for item {idx} ({sku}) must be a whole number",
                          "retryable": False, "hint": "pass an integer qty"}})
        items.append(ProposalItem(sku=sku, qty=raw_qty,
                                  price_paise=CATALOG[sku]["price_paise"]))
    proposal = Proposal(mission_id=mission.mission_id, items=tuple(items))

    # R6 contract: state["proposal_ts"] is {mission_id: [ts, ...]}.
    # The signed mission snapshot also rides along so the upsell engine
    # can pre-gate offers against the same bounds the gateway enforces.
    #
    # The rate window is proof memory, so it lives in SQLite: an
    # in-process list reset to empty on every restart, which let a
    # mission past R6 simply by restarting the server. The history is
    # read back from disk and handed to the (still pure) gateway.
    now_proposal = int(time.time())
    store.execute(
        "INSERT INTO proposal_events (mission_id, ts) VALUES (?, ?)",
        (mission.mission_id, now_proposal))
    recent_ts = [int(r["ts"]) for r in store.query(
        "SELECT ts FROM proposal_events WHERE mission_id = ? AND ts > ? "
        "ORDER BY ts", (mission.mission_id, now_proposal - 600))]
    state = mission_state.setdefault(mission.mission_id, {"proposal_ts": {}})
    state["proposal_ts"][mission.mission_id] = recent_ts
    # R8 reads revocation from the same durable record the executor checks.
    if revocation.is_revoked(mission.mission_id):
        state["aborted_missions"] = {mission.mission_id}
    state["mission"] = {
        "intent": mission.intent,
        "budget_paise": mission.budget_paise,
        "allowed_categories": list(mission.allowed_categories),
        "forbidden_categories": list(mission.forbidden_categories),
        "upsell_cap": mission.upsell_cap,
        "expires_at": mission.expires_at,
        "signature": mission.signature,
    }

    structured = evaluate_full(
        mission=mission, proposal=proposal, catalog=CATALOG,
        verify_fn=mission_verify.verify_mission,
        state=state, now_ts=int(time.time()),
        chain_ok=chain.verify_strict()[0],
        protocol_scope=req.protocol_scope,
    )

    decision_str = structured["decision"]
    first_failure = structured["first_failure"]
    proposal_hash = structured["proposal_hash"]

    seq = chain.append(
        "gateway",
        "verdict_emitted",
        {
            "decision": decision_str,
            "rule_id": first_failure["rule_id"] if first_failure else None,
            "proposal_hash": proposal_hash,
            "mission_id": mission.mission_id,
            "rule_matrix": [
                {"rule_id": r["rule_id"], "status": r["status"],
                 "reason": r["reason"]}
                for r in structured["rules"]
            ],
        },
    )
    bound = VerdictSeq(seq, Verdict(
        decision=Decision(decision_str),
        rule_id=first_failure["rule_id"] if first_failure else None,
        reason=structured["verdict_reason"],
        proposal_hash=proposal_hash,
        seq=seq,
    ))
    verdicts[seq] = bound

    # PERSIST: verdicts and bindings must outlive the process.
    store.execute(
        "INSERT OR REPLACE INTO verdicts "
        "(seq, decision, rule_id, reason, proposal_hash, mission_id, "
        " created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (seq, decision_str,
         first_failure["rule_id"] if first_failure else None,
         structured["verdict_reason"],
         proposal_hash or "", mission.mission_id, int(time.time()))
    )

    # REGISTER APPROVAL BINDING (exact, multi-field) on APPROVE.
    if decision_str == "APPROVE":
        list_total = sum(i.price_paise * i.qty for i in items)
        bind_amount = list_total
        if settlement is not None:
            # THE NEGOTIATION MAY ONLY EVER MOVE THE PRICE DOWN.
            #
            # The gateway has just approved this basket at catalog list
            # price against the shopper's signed budget. Binding a larger
            # amount than that would mean the negotiation layer had
            # authorized a spend the deterministic rules never saw, which
            # is precisely the hole three bargaining language models
            # should not be given.
            #
            # So the ceiling the gateway approved is the ceiling, and a
            # negotiated settlement above it is refused outright rather
            # than trimmed to fit.
            if settlement.amount_paise > list_total:
                raise HTTPException(409, detail={
                    "ok": False,
                    "error": {
                        "error_code": "SETTLEMENT_ABOVE_APPROVED_CEILING",
                        "rule_id": None,
                        "message": (
                            f"negotiated total {settlement.amount_paise} "
                            f"exceeds the approved list ceiling {list_total}"),
                        "retryable": False,
                        "hint": "the negotiation may only lower the price",
                    }})
            bind_amount = settlement.amount_paise

        register_binding(
            seq,
            mission_id=mission.mission_id,
            proposal_hash=proposal_hash or "",
            cart_hash=proposal_hash or "",
            quote_id="",
            amount_paise=bind_amount,
            currency=mission.currency if mission.currency is not None else "INR",
            skus=[(i.sku, i.qty) for i in items],
            mandate_version=MANDATE_VERSION,
            merchant_id=settlement.merchant_id if settlement else "",
            negotiation_transcript_hash=(
                settlement.transcript_hash if settlement else ""),
            # The executor enforces this across every purchase in the
            # mission, not just this one (same formula as R1).
            mission_budget_paise=int(mission.budget_paise * mission.upsell_cap),
        )
        approved_bindings[seq] = proposal_hash or ""

    return {
        "ok": True,
        "seq": seq,
        "data": {
            "decision": decision_str,
            "rule_id": first_failure["rule_id"] if first_failure else None,
            "reason": structured["verdict_reason"],
            "proposal_hash": proposal_hash,
            "rule_matrix": structured["rules"],
            "effective_budget_paise": structured.get("effective_budget_paise"),
            "merchant_id": structured.get("merchant_id"),
            "policy_version": "sellable-v1.0",
        },
    }


@router.get("/tools/explain_reject")
async def tool_explain_reject(seq: int):
    """Human-readable story of why the verdict at seq was emitted."""
    b = verdicts.get(seq)
    if not b:
        raise HTTPException(404, detail=f"no verdict at seq {seq}")
    v = b.v
    return {"seq": seq, "decision": v.decision.value, "rule_id": v.rule_id,
            "reason": v.reason, "proposal_hash": v.proposal_hash}


@router.get("/policy")
async def policy():
    """Machine-readable rules so agents can self-gate pre-proposal.

    Derived from the canonical RULE_REGISTRY — single source of truth.
    """
    from .gateway.registry import RULE_REGISTRY

    return {"rules_count": len(RULE_REGISTRY), "rules": RULE_REGISTRY}


@router.post("/tools/create_order", dependencies=[Depends(require_api_key)])
async def tool_create_order(req: CreateOrderReq,
                            x_idempotency_key: str = Header(default=""),
                            x_sellable_fault: str = Header(default="")):
    """Cross the money boundary — once, durably, and never ambiguously.

    Order of operations matters more than any single check here:

      1. Look up the durable execution row FIRST. A replay of an intent we
         already executed returns the original order instead of opening a
         second payment.
      2. Only then verify (and atomically consume) the approval binding.
      3. Record REMOTE_ATTEMPTED on disk BEFORE the network call, so a crash
         mid-flight is recoverable as "unknown" rather than lost.
      4. Classify the outcome. A timeout is neither success nor failure —
         it becomes RECONCILIATION_REQUIRED and is resolved against the
         provider's authoritative state.

    G1 INVARIANT (strict): every field of the ApprovalBinding must match
    (mission_id, proposal_hash, cart_hash, quote_id, amount, currency, sku
    set) and the binding must be unconsumed. No binding match = no order.
    """
    from . import execution as ex
    from . import execution_provider as provider_mod
    from .approval import get as get_binding
    from .approval import verify as verify_binding

    idem = (x_idempotency_key or "").strip()
    if not idem:
        raise HTTPException(400, detail="X-Idempotency-Key header required")

    q = quotes.get(req.quote_id)
    if not q:
        raise HTTPException(404, detail=f"quote {req.quote_id} not found")
    if time.time() > q["expires_at"]:
        raise HTTPException(409, detail={
            "ok": False,
            "error": {"error_code": "QUOTE_EXPIRED", "rule_id": "R10_EXPIRY",
                      "message": f"quote {req.quote_id} expired",
                      "retryable": True,
                      "hint": "request a fresh quote"}})

    # ---- STEP 1: durable business-level idempotency -------------------
    # The execution id is derived from the authorization itself, so the
    # same authorized intent always lands on the same row no matter what
    # the client sends in its header.
    execution_id = ex.derive_execution_id(
        q["mission_id"], req.proposal_hash, req.approve_seq)
    existing = ex.get(execution_id)

    if existing is not None and existing["state"] == ex.EXECUTED:
        order_id = existing["remote_order_id"] or ""
        known = orders.get(order_id, {})
        return {"order_id": order_id,
                "amount_paise": existing["amount_paise"],
                "amount_display": Money.from_paise(existing["amount_paise"]).format_inr(),
                "currency": existing["currency"],
                "status": known.get("status", "created"),
                "execution_id": execution_id,
                "execution_state": ex.EXECUTED,
                "provider": existing["provider"],
                "duplicate": True,
                "checkout_url": f"/checkout/{order_id}"}

    if existing is not None and existing["state"] in (
            ex.REMOTE_ATTEMPTED, ex.RECONCILIATION_REQUIRED):
        # The authorization was already spent on an attempt whose outcome
        # is unknown. Re-attempting could double-charge. Reconcile first.
        raise HTTPException(409, detail={
            "ok": False,
            "error": {
                "error_code": "RECONCILIATION_REQUIRED",
                "rule_id": None,
                "message": ("a previous execution of this authorization has an "
                            "unknown outcome; resolve it before retrying"),
                "retryable": False,
                "execution_id": execution_id,
                "execution_state": existing["state"],
                "hint": f"POST /executions/{execution_id}/reconcile",
            }})

    if existing is not None and existing["state"] == ex.FAILED:
        raise HTTPException(409, detail={
            "ok": False,
            "error": {
                "error_code": "EXECUTION_ALREADY_FAILED",
                "message": "this authorization was consumed by a failed "
                           "execution; a new proposal and approval are required",
                "retryable": False,
                "execution_id": execution_id,
                "remote_error_code": existing["remote_error_code"],
            }})

    resuming = existing is not None  # APPROVED / EXECUTION_PENDING: never dispatched

    # Header-level replay of a *different* authorization still short-circuits.
    if not resuming and idem in idempotency_seen:
        prior = orders[idempotency_seen[idem]]
        return {"order_id": prior["order_id"],
                "amount_paise": prior["amount_paise"],
                "status": prior["status"], "duplicate": True}

    quote_skus = [(item["sku"], int(item["qty"])) for item in q["items"]]

    # A negotiated quote knows which merchant won and over which
    # transcript. Both are read from the server's own quote record, never
    # from the request -- a client cannot mint a quote, so it cannot
    # assert a merchant either. An ordinary quote has neither, and a
    # binding with neither pinned skips the check.
    negotiated = q.get("negotiated") or {}

    # Money-boundary currency guard: read the currency from the stored
    # approval binding before checking/consuming it. Both Razorpay and
    # Stripe providers currently execute in INR paise, so any non-INR
    # approval is refused fail-closed even across restarts or catalog
    # changes.
    stored_binding = get_binding(req.approve_seq)
    if stored_binding is not None and stored_binding.currency != "INR":
        chain.append(
            "executor",
            "unsupported_payment_currency",
            {
                "mission_id": q["mission_id"],
                "quote_id": req.quote_id,
                "currency": stored_binding.currency,
            },
            error_code="UNSUPPORTED_PAYMENT_CURRENCY",
            review_state="blocked",
        )
        raise HTTPException(
            422,
            detail={
                "ok": False,
                "error": {
                    "error_code": "UNSUPPORTED_PAYMENT_CURRENCY",
                    "rule_id": "R14_CURRENCY",
                    "message": (
                        f"payment providers currently execute INR only; "
                        f"currency {stored_binding.currency!r} cannot be charged as INR"
                    ),
                    "retryable": False,
                },
            },
        )

    # ---- STEP 2: binding gate -----------------------------------------
    # Checked here WITHOUT consuming. Every other check that can refuse a
    # legitimate request for a recoverable reason (a mandate signed with
    # the wrong amount, say) runs before the binding is consumed, so the
    # user can correct it and retry the same approval. Consumption is the
    # last step before the execution row is opened (STEP 2c).
    binding_args = dict(
        seq=req.approve_seq,
        mission_id=q["mission_id"],
        proposal_hash=req.proposal_hash,
        cart_hash=req.proposal_hash,
        quote_id=req.quote_id,
        amount_paise=q["total_paise"],
        currency="INR",
        skus=quote_skus,
        merchant_id=str(negotiated.get("merchant_id", "")),
        negotiation_transcript_hash=str(
            negotiated.get("transcript_hash", "")),
    )
    if not resuming:
        ok, code, _binding = verify_binding(**binding_args, consume=False)
        if not ok:
            chain.append(
                "executor", "binding_rejected",
                {"mission_id": q["mission_id"],
                 "approve_seq": req.approve_seq,
                 "proposal_hash_prefix": req.proposal_hash[:16] if req.proposal_hash else "",
                 "code": code},
                error_code=code,
                review_state="blocked_binding",
            )
            raise HTTPException(403, detail={
                "ok": False,
                "error": {
                    "error_code": code,
                    "rule_id": None,
                    "message": f"approval binding failed: {code}",
                    "retryable": False,
                    "hint": "binding has expired or changed; re-submit proposal",
                }})

        legacy = verify_legacy(req.approve_seq)
        if legacy != req.proposal_hash:
            raise HTTPException(403, detail={
                "ok": False,
                "error": {"error_code": "ORDER_HASH_MISMATCH",
                          "message": "legacy binding mismatch"}})
    else:
        _binding = None

    # INV-3: user-signed intent + cart mandates required before any order.
    intent_blob = req.intent_mandate
    cart_blob = req.cart_mandate
    total_paise = q["total_paise"]
    if intent_blob is None or cart_blob is None:
        chain.append("executor", "mandate_rejected",
                     {"mission_id": q["mission_id"], "order_blocked": True},
                     error_code="MANDATE_MISSING",
                     review_state="blocked_mandate")
        raise HTTPException(422, detail={
            "error": "MANDATE_REQUIRED", "code": "MANDATE_MISSING",
            "detail": "INV-3: user-signed intent + cart mandates required"})
    try:
        # The verified payload — not the outer {payload, sig} blob — is
        # what carries the trading limits parsed below. Anything read
        # from the blob itself would silently miss every signed field.
        intent_payload = verify_intent(
            intent_blob, order_total_paise=total_paise,
            expected_mission_id=q["mission_id"])
        verify_cart(cart_blob, proposal_hash=req.proposal_hash,
                    amount_paise=total_paise,
                    expected_mission_id=q["mission_id"],
                    approval_issued_at=_binding.issued_at if _binding else None)
    except MandateError as exc:
        chain.append("executor", "mandate_rejected",
                     {"mission_id": q["mission_id"], "code": exc.code},
                     error_code=exc.code,
                     review_state="blocked_mandate")
        raise HTTPException(403, detail={
            "error": "MANDATE_REJECTED", "code": exc.code})
    chain.append("executor", "mandate_verified",
                 {"mission_id": q["mission_id"],
                  "cart_hash": req.proposal_hash,
                  "amount_paise": total_paise},
                 review_state="verified")

    # ---- STEP 2c: mandate-enforced limits (outside the model) ----
    # -------------------------------------------------------------------
    # Limits are read from the VERIFIED intent payload. Units: the
    # mandate's *_inr fields are whole INR rupees and are converted to
    # paise here (1 INR = 100 paise) before any comparison with paise
    # amounts; max_leverage is a dimensionless ratio; counts are counts.
    # A field absent from the signed payload (a pre-v2 shopping mandate)
    # means no limit — never a default invented by the executor — so
    # existing signed mandates keep executing exactly as they did.
    instruments = intent_payload.get("instruments", [])
    max_order_inr = _mandate_field(intent_payload, "max_order_inr")
    max_order_paise = max_order_inr * 100
    max_position_inr = _mandate_field(intent_payload, "max_position_inr")
    max_position_paise = max_position_inr * 100
    max_leverage = (
        _mandate_field_float(intent_payload, "max_leverage")
        if "max_leverage" in intent_payload else None)
    max_orders_per_day = _mandate_field(intent_payload, "max_orders_per_day")
    max_daily_loss_inr = _mandate_field(intent_payload, "max_daily_loss_inr")
    max_daily_loss_paise = max_daily_loss_inr * 100

    # 1. Instrument filter: instrument not in instruments -> refused.
    quote_skus = [(item["sku"], int(item["qty"])) for item in q["items"]]
    if instruments:
        allowed = tuple(str(s) for s in instruments)
        for sku, _qty in quote_skus:
            if sku not in allowed:
                chain.append("executor", "instrument_filter_refused",
                             {"mission_id": q["mission_id"], "sku": sku,
                              "allowed": allowed},
                             error_code="INSTRUMENT_NOT_ALLOWED",
                             review_state="blocked_instrument")
                raise HTTPException(403, detail={
                    "ok": False,
                    "error": {"error_code": "INSTRUMENT_NOT_ALLOWED",
                              "rule_id": "R_INSTRUMENT",
                              "message": f"{sku} is not in the allowed instruments {allowed}"},
                    "retryable": False,
                    "hint": f"only trade instruments in {allowed}"})

    # 2. Order value: computed from upstream's own quote x quantity.
    # Model-supplied price is ignored (same principle as server-side pricing):
    # q["total_paise"] is server-computed from CATALOG. The mandate cap is
    # enforced independently of the mission budget/ceiling — an order can
    # be within both and still exceed max_order_inr.
    if max_order_paise > 0 and total_paise > max_order_paise:
        chain.append("executor", "order_value_exceeded",
                     {"mission_id": q["mission_id"], "amount_paise": total_paise,
                      "max_order_paise": max_order_paise},
                     error_code="ORDER_VALUE_EXCEEDED",
                     review_state="blocked_order_value")
        raise HTTPException(403, detail={
            "ok": False,
            "error": {"error_code": "ORDER_VALUE_EXCEEDED",
                      "rule_id": "R_ORDER_VALUE",
                      "message": f"order value {total_paise} paise exceeds "
                                 f"max_order_inr {max_order_inr} INR "
                                 f"({max_order_paise} paise)"},
            "retryable": False,
            "hint": "reduce order size within the mandate limit"})

    # 3. Position limit: prospective position must not exceed
    # max_position_inr. Position is the sum of FILLED order amounts for
    # this mission (_current_position_paise) — a ledger kept entirely
    # separate from the _daily_loss counter below, so a position held
    # at zero loss still counts, and losses never inflate a position.
    current_position_paise = _current_position_paise(q["mission_id"])
    prospective_position_paise = current_position_paise + total_paise
    if max_position_paise > 0 and prospective_position_paise > max_position_paise:
        chain.append("executor", "position_limit_exceeded",
                     {"mission_id": q["mission_id"],
                      "current_position_paise": current_position_paise,
                      "prospective_position_paise": prospective_position_paise,
                      "max_position_paise": max_position_paise},
                     error_code="POSITION_LIMIT_EXCEEDED",
                     review_state="blocked_position")
        raise HTTPException(403, detail={
            "ok": False,
            "error": {"error_code": "POSITION_LIMIT_EXCEEDED",
                      "rule_id": "R_POSITION_LIMIT",
                      "message": f"prospective position value "
                                 f"{prospective_position_paise} paise exceeds "
                                 f"max_position_inr {max_position_inr} INR "
                                 f"({max_position_paise} paise)"},
            "retryable": False,
            "hint": "reduce position size within the limit"})

    # 4. Order-count limit: max orders per day.
    now_ts = int(time.time())
    recent_orders_count = len([
        oid for oid, o in orders.items()
        if o.get("mission_id") == q["mission_id"]
        and now_ts - o.get("created_at", now_ts) < 86400
    ])
    if max_orders_per_day > 0 and recent_orders_count >= max_orders_per_day:
        chain.append("executor", "order_count_exceeded",
                     {"mission_id": q["mission_id"], "count": recent_orders_count,
                      "max": max_orders_per_day},
                     error_code="ORDER_COUNT_EXCEEDED",
                     review_state="blocked_order_count")
        raise HTTPException(403, detail={
            "ok": False,
            "error": {"error_code": "ORDER_COUNT_EXCEEDED",
                      "rule_id": "R_ORDER_COUNT",
                      "message": f"{recent_orders_count} orders today (max {max_orders_per_day}) for mission {q['mission_id']}"},
            "retryable": False,
            "hint": f"wait until tomorrow or get a new mandate (max {max_orders_per_day} orders per day)"})

    # 5. Daily loss limit: kill switch. This reads ONLY the loss counter
    # (_daily_loss, paise, reloaded from SQLite at import) — the position
    # ledger above never feeds it. Once losses reach max_daily_loss_inr
    # (converted from whole INR to paise), refuse all orders until the
    # next day or a newly signed mandate.
    if max_daily_loss_paise > 0 and _daily_loss.get(q["mission_id"], 0) >= max_daily_loss_paise:
        chain.append("executor", "daily_loss_kill_switch",
                     {"mission_id": q["mission_id"], "losses": _daily_loss.get(q["mission_id"], 0),
                      "max_daily_loss_paise": max_daily_loss_paise},
                     error_code="DAILY_LOSS_KILL_SWITCH",
                     review_state="blocked_daily_loss")
        raise HTTPException(403, detail={
            "ok": False,
            "error": {"error_code": "DAILY_LOSS_KILL_SWITCH",
                      "rule_id": "R_DAILY_LOSS",
                      "message": f"daily losses {_daily_loss.get(q['mission_id'], 0)} paise >= max_daily_loss_inr {max_daily_loss_inr} INR ({max_daily_loss_paise} paise); kill switch activated"},
            "retryable": False,
            "hint": "daily loss limit reached; no orders until next day or new mandate"})

    # ---- STEP 2b: mission-level conditions, re-checked at execution ----
    # An approval is evidence about the moment it was issued. Revocation
    # and cumulative spend can change after that, so both are read again
    # here, before anything is consumed or dispatched.
    if revocation.is_revoked(q["mission_id"]):
        chain.append("executor", "mission_revoked",
                     {"mission_id": q["mission_id"], "order_blocked": True},
                     error_code="MISSION_REVOKED", review_state="blocked")
        raise HTTPException(409, detail={
            "ok": False,
            "error": {"error_code": "MISSION_REVOKED", "rule_id": "R8_ABORT",
                      "message": "the mission was revoked; approvals issued "
                                 "under it can no longer execute",
                      "retryable": False}})

    budget_cap = _binding.mission_budget_paise if _binding else None
    if budget_cap is not None:
        committed = ex.committed_spend(q["mission_id"])
        if committed + total_paise > budget_cap:
            raise _budget_refusal(q["mission_id"], committed, total_paise, budget_cap)

    # Leverage limit, enforced independently of R1/budget: leverage is
    # prospective position (paise) / signed ceiling (paise). An order
    # within budget and ceiling can still breach a tighter leverage cap,
    # and cumulative fills count toward it. Absent from the signed
    # payload (legacy shopping mandate) means no leverage limit. It runs
    # after the mission-budget refusal above so that refusal keeps its
    # established error and precedence when both would fire; either way
    # the approval is not yet consumed, so a refusal never burns it.
    if max_leverage is not None:
        ceiling_paise = int(intent_payload.get("ceiling_paise", 0) or 0)
        leverage = (prospective_position_paise / ceiling_paise
                    if ceiling_paise > 0 else float("inf"))
        if leverage > max_leverage:
            chain.append("executor", "leverage_limit_exceeded",
                         {"mission_id": q["mission_id"],
                          "prospective_position_paise": prospective_position_paise,
                          "ceiling_paise": ceiling_paise,
                          "leverage": leverage,
                          "max_leverage": max_leverage},
                         error_code="LEVERAGE_LIMIT_EXCEEDED",
                         review_state="blocked_leverage")
            raise HTTPException(403, detail={
                "ok": False,
                "error": {"error_code": "LEVERAGE_LIMIT_EXCEEDED",
                          "rule_id": "R_LEVERAGE_LIMIT",
                          "message": f"leverage {leverage:.4f} "
                                     f"(prospective position "
                                     f"{prospective_position_paise} paise / "
                                     f"ceiling {ceiling_paise} paise) exceeds "
                                     f"max_leverage {max_leverage}"},
                "retryable": False,
                "hint": "reduce position size or obtain a mandate with a "
                        "higher leverage cap"})

    # ---- STEP 2c: consume the approval (atomic, single use) -----------
    if not resuming:
        ok, code, _binding = verify_binding(**binding_args)
        if not ok:
            chain.append(
                "executor", "binding_rejected",
                {"mission_id": q["mission_id"],
                 "approve_seq": req.approve_seq,
                 "code": code},
                error_code=code, review_state="blocked_binding")
            raise HTTPException(403, detail={
                "ok": False,
                "error": {"error_code": code, "rule_id": None,
                          "message": f"approval binding failed: {code}",
                          "retryable": False}})

    # ---- STEP 3: durable execution record ----------------------------
    idem_key = rp_client.derive_idempotency_key(
        "create_order", q["mission_id"], req.proposal_hash, req.approve_seq)
    provider = provider_mod.get_provider()

    try:
        row, _created = ex.open_execution(
            mission_id=q["mission_id"], proposal_hash=req.proposal_hash,
            approve_seq=req.approve_seq, quote_id=req.quote_id,
            amount_paise=total_paise, currency="INR",
            idempotency_key=idem_key, provider=provider.name,
            budget_cap_paise=budget_cap, check_revoked=True)
    except ex.MissionBudgetExhausted as exc:
        # Lost a race with another purchase in the same mission between
        # the pre-check and here. Fail closed.
        raise _budget_refusal(q["mission_id"], exc.committed_paise,
                              exc.amount_paise, exc.cap_paise) from exc
    except ex.MissionRevoked as exc:
        raise HTTPException(409, detail={
            "ok": False,
            "error": {"error_code": "MISSION_REVOKED", "rule_id": "R8_ABORT",
                      "message": "the mission was revoked",
                      "retryable": False}}) from exc

    if row["state"] == ex.APPROVED:
        try:
            ex.transition(execution_id, ex.EXECUTION_PENDING)
        except ex.IllegalTransition:
            pass  # another request advanced it first; the claim below decides

    # execution_id is the unique identity of this authorization's attempt.
    # It rides in the provider's notes so reconciliation and the replay
    # check below can recognise THIS order, not merely an order for an
    # identical basket.
    notes = {"quote_id": q["quote_id"],
             "mission_id": q["mission_id"],
             "proposal_hash": req.proposal_hash,
             "execution_id": execution_id}
    fault = (x_sellable_fault or "").strip()
    if fault:
        # Fault injection simulates the CLIENT's view of the provider call —
        # a lost response, a reset connection, a definitive refusal. It never
        # fabricates an outcome: every injected fault takes the same code
        # path a genuine one would, so the state machine and reconciler are
        # exercised for real. It is recorded in the audit chain precisely so
        # that a drill can never be mistaken for an organic incident.
        if fault not in _INJECTABLE_FAULTS:
            raise HTTPException(400, detail={
                "ok": False,
                "error": {"error_code": "UNKNOWN_FAULT",
                          "message": f"{fault!r} is not an injectable fault",
                          "injectable": sorted(_INJECTABLE_FAULTS)}})
        notes["_fault"] = fault
        chain.append("executor", "fault_injected",
                     {"execution_id": execution_id, "fault": fault,
                      "provider": provider.name,
                      "note": "deliberate reliability drill, not an incident"},
                     review_state="drill")

    # STEP 3b: has this exact authorization already been paid at the
    # provider? Normally no. It can be yes if local state was rolled back
    # (a database restored from a backup taken before the payment): the
    # binding then reads unconsumed and the execution row is gone, but the
    # provider -- outside the rollback boundary -- still holds the order,
    # tagged with this deterministic execution_id. Adopt it instead of
    # paying twice. If the provider cannot be read, nothing is dispatched
    # and the row stays EXECUTION_PENDING, which is safe to retry.
    #
    # A drill that by construction sends nothing (`remote_lost`,
    # `remote_reject`) has nothing to replay-check and must not touch the
    # provider at all, so it skips this read.
    try:
        prior = None if fault in ("remote_lost", "remote_reject") else \
            provider.find_order_by_correlation(
                proposal_hash=req.proposal_hash, amount_paise=total_paise,
                execution_id=execution_id, quote_id=q["quote_id"])
    except Exception as exc:
        raise HTTPException(503, detail={
            "ok": False,
            "error": {"error_code": "REPLAY_CHECK_UNAVAILABLE",
                      "message": "could not confirm with the provider that this "
                                 "authorization has not already been paid; "
                                 "nothing was dispatched",
                      "detail": str(exc)[:200],
                      "execution_id": execution_id,
                      "retryable": True}}) from exc
    if prior is not None:
        try:
            ex.transition(execution_id, ex.REMOTE_ATTEMPTED)
        except ex.IllegalTransition:
            current = ex.get(execution_id)
            raise HTTPException(409, detail={
                "ok": False,
                "error": {"error_code": "EXECUTION_IN_PROGRESS",
                          "message": "another request is already executing "
                                     "this authorization",
                          "execution_id": execution_id,
                          "execution_state": current["state"] if current else "UNKNOWN",
                          "retryable": False}})
        _persist_order(prior, q, req, idem, total_paise)
        ex.transition(execution_id, ex.EXECUTED, remote_order_id=prior["id"])
        chain.append("executor", "replay_adopted_existing_order",
                     {"execution_id": execution_id, "order_id": prior["id"],
                      "mission_id": q["mission_id"]},
                     idempotency_key=idem_key, review_state="reconciled")
        return {"order_id": prior["id"], "amount_paise": total_paise,
                "amount_display": Money.from_paise(total_paise).format_inr(),
                "currency": "INR", "status": prior.get("status", "created"),
                "execution_id": execution_id,
                "execution_state": ex.EXECUTED,
                "provider": provider.name,
                "duplicate": True,
                "adopted_from_provider": True,
                "checkout_url": f"/checkout/{prior['id']}"}

    # STEP 4: the attempt is recorded on disk BEFORE it is dispatched.
    # If the process dies on the next line, boot recovery finds this row
    # in REMOTE_ATTEMPTED and moves it to RECONCILIATION_REQUIRED.
    # The REMOTE_ATTEMPTED transition IS the dispatch claim: it is a
    # conditional UPDATE, so exactly one concurrent request can take it.
    # Everyone else learns that an attempt is already in flight and backs
    # off rather than firing a second payment.
    try:
        ex.transition(execution_id, ex.REMOTE_ATTEMPTED)
    except ex.IllegalTransition:
        current = ex.get(execution_id)
        raise HTTPException(409, detail={
            "ok": False,
            "error": {
                "error_code": "EXECUTION_IN_PROGRESS",
                "message": "another request is already executing this "
                           "authorization",
                "execution_id": execution_id,
                "execution_state": current["state"] if current else "UNKNOWN",
                "retryable": False,
            }})
    chain.append("executor", "remote_attempted",
                 {"execution_id": execution_id,
                  "mission_id": q["mission_id"],
                  "amount_paise": total_paise,
                  "provider": provider.name},
                 idempotency_key=idem_key,
                 review_state="in_flight")

    try:
        rp = provider.create_order(
            amount_paise=total_paise,
            receipt=f"rcpt_{q['quote_id'][:12]}",
            notes=notes,
            idempotency_key=idem_key,
        )
    except ex.DefiniteRemoteFailure as exc:
        ex.transition(execution_id, ex.FAILED,
                      remote_error_code=exc.code, last_error=str(exc))
        chain.append("executor", "execution_failed",
                     {"execution_id": execution_id, "code": exc.code},
                     error_code=exc.code, review_state="failed")
        raise HTTPException(502, detail={
            "ok": False,
            "error": {"error_code": "REMOTE_REJECTED",
                      "message": str(exc),
                      "execution_id": execution_id,
                      "execution_state": ex.FAILED,
                      "retryable": False}})
    except ex.AmbiguousRemoteOutcome as exc:
        # Whether the request ever left matters to the reconciler: if it
        # provably did not, an empty authoritative read is conclusive and
        # need not wait out the provider's consistency window.
        ex.transition(execution_id, ex.RECONCILIATION_REQUIRED,
                      remote_error_code=(None if getattr(exc, "dispatched", True)
                                         else ex.NEVER_DISPATCHED),
                      last_error=str(exc))
        chain.append("executor", "execution_ambiguous",
                     {"execution_id": execution_id, "reason": str(exc)},
                     error_code="AMBIGUOUS_REMOTE_OUTCOME",
                     review_state="reconciliation_required")
        raise HTTPException(202, detail={
            "ok": False,
            "error": {
                "error_code": "RECONCILIATION_REQUIRED",
                "message": ("the provider's outcome is unknown; no success or "
                            "failure has been assumed"),
                "detail": str(exc),
                "execution_id": execution_id,
                "execution_state": ex.RECONCILIATION_REQUIRED,
                "retryable": False,
                "hint": f"POST /executions/{execution_id}/reconcile",
            }})

    _persist_order(rp, q, req, idem, total_paise)
    ex.transition(execution_id, ex.EXECUTED, remote_order_id=rp["id"])
    chain.append("executor", "order_created",
                 {"order_id": rp["id"], "amount_paise": total_paise,
                  "mission_id": q["mission_id"],
                  "execution_id": execution_id,
                  "provider": provider.name},
                 idempotency_key=idem_key,
                 review_state="auto_approved")

    return {"order_id": rp["id"], "amount_paise": total_paise,
            "amount_display": Money.from_paise(total_paise).format_inr(),
            "currency": "INR", "status": "created",
            "execution_id": execution_id,
            "execution_state": ex.EXECUTED,
            "provider": provider.name,
            "razorpay_key_id": os.environ.get("RAZORPAY_KEY_ID", ""),
            "checkout_url": f"/checkout/{rp['id']}"}


def _budget_refusal(mission_id: str, committed: int, amount: int,
                    cap: int) -> HTTPException:
    chain.append("executor", "mission_budget_exhausted",
                 {"mission_id": mission_id, "committed_paise": committed,
                  "amount_paise": amount, "budget_paise": cap},
                 error_code="MISSION_BUDGET_EXHAUSTED", review_state="blocked")
    return HTTPException(409, detail={
        "ok": False,
        "error": {"error_code": "MISSION_BUDGET_EXHAUSTED", "rule_id": "R1_BUDGET",
                  "message": (f"{committed} paise already committed in this "
                              f"mission; {amount} more would exceed its "
                              f"budget of {cap}"),
                  "committed_paise": committed, "budget_paise": cap,
                  "retryable": False}})


class RevokeReq(BaseModel):
    mission_id: str
    reason: str = ""


@router.post("/tools/revoke_mission", dependencies=[Depends(require_api_key)])
async def tool_revoke_mission(req: RevokeReq):
    """Revoke a mission. New proposals fail R8 and approvals already issued
    under it can no longer execute. Idempotent; never un-revokes."""
    newly = revocation.revoke(req.mission_id, req.reason)
    chain.append("user", "mission_revoked",
                 {"mission_id": req.mission_id, "reason": req.reason[:200]},
                 review_state="revoked")
    return {"ok": True, "mission_id": req.mission_id, "revoked": True,
            "already_revoked": not newly}


def _persist_order(rp: dict, q: dict, req: "CreateOrderReq", idem: str,
                   total_paise: int) -> None:
    """Record the order locally. Called only after a definitive success."""
    orders[rp["id"]] = {
        "order_id": rp["id"], "amount_paise": total_paise,
        "quote_id": q["quote_id"], "mission_id": q["mission_id"],
        "proposal_hash": req.proposal_hash, "idempotency_key": idem,
        "status": "created", "created_at": int(time.time()),
    }
    idempotency_seen[idem] = rp["id"]
    store.execute(
        "INSERT OR REPLACE INTO orders "
        "(order_id, idempotency_key, amount_paise, status, quote_id, "
        " mission_id, proposal_hash, approve_seq, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (rp["id"], idem, total_paise, "created", q["quote_id"],
         q["mission_id"], req.proposal_hash, req.approve_seq, int(time.time()))
    )


@router.get("/tools/check_payment/{order_id}")
async def tool_check_payment(order_id: str):
    """Local ledger first, payment provider API as authority."""
    local = orders.get(order_id)
    if not local:
        raise HTTPException(404, detail=f"order {order_id} not found")
    if order_id.startswith("pi_"):
        from . import execution_provider as ep
        from . import stripe_client as sc

        try:
            pi = sc.fetch_payment_intent(order_id)
            normalized = ep.StripeTestProvider._normalize_pi(pi)
            stripe_status = normalized["status"]
            stripe_paid = stripe_status == "captured"
        except Exception:
            stripe_status, stripe_paid = "api_error", False
        return {
            "order_id": order_id,
            "amount_paise": local["amount_paise"],
            "status": stripe_status if stripe_status != "api_error" else local["status"],
            "local_status": local["status"],
            "provider": ep.STRIPE_TEST,
            "stripe_status": stripe_status,
            "paid": stripe_paid,
        }
    try:
        rp = rp_client.fetch_order(order_id)
        rp_status, rp_paid = rp.get("status"), rp.get("paid", False)
    except Exception:
        rp_status, rp_paid = "api_error", False
    return {"order_id": order_id,
            "amount_paise": local["amount_paise"],
            "status": rp_status if rp_status != "api_error" else local["status"],
            "local_status": local["status"],
            "razorpay_status": rp_status, "paid": rp_paid}


@router.get("/tools/upsell_offers")
async def tool_upsell_offers(mission_id: str, skus: str):
    """Get PRE-GATED upsell offers for a proposed cart.

    Offers are bounded by the mission's signed upsell_cap — the engine
    never offers anything the gateway would reject. Every offer event
    lands in the audit chain.
    """
    sku_list = [s.strip() for s in skus.split(",") if s.strip()]

    for sku in sku_list:
        if sku not in CATALOG:
            raise HTTPException(400, detail={
                "ok": False,
                "error": {"error_code": "SKU_NOT_FOUND", "rule_id": None,
                          "message": f"unknown sku {sku}", "retryable": False}})

    mission_data = mission_state.get(mission_id, {}).get("mission")
    if not mission_data:
        return {"offers": [], "count": 0,
                "reason": "mission not found or expired"}

    mission = Mission(
        mission_id=mission_id,
        intent=mission_data.get("intent", ""),
        budget_paise=mission_data.get("budget_paise", 0),
        allowed_categories=tuple(mission_data.get("allowed_categories", ())),
        forbidden_categories=tuple(mission_data.get("forbidden_categories", ())),
        upsell_cap=float(mission_data.get("upsell_cap", 1.3)),
        expires_at=int(mission_data.get("expires_at", 0)),
        signature=mission_data.get("signature", ""),
    )

    offers = generate_upsell_offers(sku_list, CATALOG, mission)

    chain.append("merchant_ai", "upsell_offered", {
        "mission_id": mission_id,
        "cart_skus": sku_list,
        "offer_count": len(offers),
        "offers": [
            {"from": o["from_sku"], "to": o["to_sku"],
             "delta_paise": o["delta_paise"]}
            for o in offers
        ],
    })

    return {"offers": offers, "count": len(offers)}


@router.get("/tools/crosssell_offers")
async def tool_crosssell_offers(mission_id: str, skus: str):
    """Get PRE-GATED cross-sell offers based on product compatibility."""
    sku_list = [s.strip() for s in skus.split(",") if s.strip()]

    for sku in sku_list:
        if sku not in CATALOG:
            raise HTTPException(400, detail={
                "ok": False,
                "error": {"error_code": "SKU_NOT_FOUND", "rule_id": None,
                          "message": f"unknown sku {sku}", "retryable": False}})

    mission_data = mission_state.get(mission_id, {}).get("mission")
    if not mission_data:
        return {"offers": [], "count": 0,
                "reason": "mission not found or expired"}

    mission = Mission(
        mission_id=mission_id,
        intent=mission_data.get("intent", ""),
        budget_paise=mission_data.get("budget_paise", 0),
        allowed_categories=tuple(mission_data.get("allowed_categories", ())),
        forbidden_categories=tuple(mission_data.get("forbidden_categories", ())),
        upsell_cap=float(mission_data.get("upsell_cap", 1.3)),
        expires_at=int(mission_data.get("expires_at", 0)),
        signature=mission_data.get("signature", ""),
    )

    offers = find_cross_sell_candidates(sku_list, CATALOG, mission)

    chain.append("merchant_ai", "crosssell_offered", {
        "mission_id": mission_id,
        "cart_skus": sku_list,
        "offer_count": len(offers),
    })

    return {"offers": offers, "count": len(offers)}


@router.post("/tools/scan_copy", dependencies=[Depends(require_api_key)])
async def scan_copy_endpoint(body: dict) -> dict:
    from .guardrails.dark_patterns import scan_copy
    return scan_copy(str(body.get("text", "")))
