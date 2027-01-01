"""
Razorpay Webhook Receiver.

Key behaviors:
1. RAW body HMAC verification before json.loads().
2. Event deduplication keyed strictly on X-Razorpay-Event-Id header,
   backed by a DURABLE processing lifecycle (RECEIVED -> APPLIED) rather
   than by "a row exists". A crash between persistence and audit must
   leave the event replayable, not silently complete.
3. Out-of-order tolerant payment status ledger (created < authorized < captured < refunded).
4. Append-only logging to events.log and audit chain on payment.captured.
5. Every event is persisted to SQLite; the dedup set and payment ledger
   are rebuilt from disk at boot, so restarts lose nothing.

WHY THE LIFECYCLE COLUMN EXISTS
-------------------------------
The obvious implementation persists the event, then audits it, then
returns 200 — and rebuilds the dedup set at boot from "every event_id in
the table". That is wrong. If the process dies after the INSERT and
before the audit append, the next boot sees the row, calls the event
already-processed, and Razorpay's retry is answered with a cheerful
duplicate-ack. The capture is now permanently missing from the audit
chain and nothing ever notices.

So an event is only *processed* once it reaches APPLIED. Rows stuck in
RECEIVED are surfaced at boot and at GET /webhook/pending, and a retry
of one is reprocessed rather than acked away.
"""

import datetime
import hashlib
import hmac
import json
import os
import time

from fastapi import APIRouter, Header, HTTPException, Request

from ..audit import chain as audit_chain
from ..store import db as store

router = APIRouter()

processed_event_ids: set[str] = set()
payment_ledger: dict[str, dict] = {}

STATUS_RANK = {
    "created": 0,
    "authorized": 1,
    "captured": 2,
    "refunded": 3,
}


def log_line(msg: str):
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line)
    try:
        with open("events.log", "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


RECEIVED = "RECEIVED"
APPLIED = "APPLIED"


def pending_events() -> list[dict]:
    """Events that were persisted but never fully applied.

    A non-empty list means a process died mid-handling. Razorpay retries
    will resolve them; until then they are visible rather than hidden.
    """
    return store.query(
        "SELECT event_id, event_type, order_id, payment_id, status, received_at "
        "FROM webhook_events WHERE processing_state IS NOT ? ORDER BY received_at",
        (APPLIED,),
    )


def _load_persisted_state() -> None:
    """Rebuild the dedup set and payment ledger from the DB on boot.

    Only APPLIED events count as processed. An event still in RECEIVED
    was interrupted, so it stays replayable.
    """
    global processed_event_ids, payment_ledger

    for row in store.query(
            "SELECT event_id FROM webhook_events WHERE processing_state = ?",
            (APPLIED,)):
        processed_event_ids.add(row["event_id"])

    stuck = pending_events()
    if stuck:
        print(f"[BOOT] webhook recovery: {len(stuck)} event(s) persisted but "
              f"not applied; they remain replayable "
              f"{[e['event_id'] for e in stuck]}")

    # Rebuild ledger by replaying persisted events through the same
    # status hierarchy the live handler uses (stale events never win).
    for ev in store.query(
        "SELECT order_id, event_type, payment_id, amount_paise, status "
        "FROM webhook_events WHERE order_id IS NOT NULL "
        "AND order_id != 'no-order' AND processing_state = ? "
        "ORDER BY received_at", (APPLIED,)
    ):
        entry = payment_ledger.setdefault(ev["order_id"], {
            "order_id": ev["order_id"],
            "payment_id": ev["payment_id"] or "",
            "status": "created",
            "amount_paise": ev["amount_paise"] or 0,
            "events": [],
            "last_event_id": "",
        })
        if ev["payment_id"] and not entry.get("payment_id"):
            entry["payment_id"] = ev["payment_id"]
        new_rank = STATUS_RANK.get(ev["status"], -1)
        old_rank = STATUS_RANK.get(entry["status"], -1)
        if new_rank > old_rank:
            entry["status"] = ev["status"]
            entry["amount_paise"] = ev["amount_paise"] or 0
        entry["events"].append({
            "event": ev["event_type"], "event_id": "(persisted)",
            "payment_id": ev["payment_id"] or "", "status": ev["status"],
            "ts": "(pre-boot)",
        })


_load_persisted_state()


@router.post("/webhook")
async def webhook(
    request: Request,
    x_razorpay_signature: str = Header(default=""),
    x_razorpay_event_id: str = Header(default=""),
):
    webhook_secret = os.environ.get("RAZORPAY_WEBHOOK_SECRET", "")
    if not webhook_secret:
        log_line("[SECURITY] WEBHOOK_SECRET missing — failing closed (503)")
        raise HTTPException(
            status_code=503,
            detail={
                "ok": False,
                "error": {
                    "error_code": "WEBHOOK_SECRET_MISSING",
                    "message": "webhook secret not configured — failing closed",
                    "retryable": False,
                },
            },
        )
    body = await request.body()

    # ---- PHASE 0: HMAC verification on RAW body (before JSON parse) ----
    expected = hmac.new(
        webhook_secret.encode("utf-8"), body, hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(
        expected.encode("utf-8"), x_razorpay_signature.encode("utf-8")
    ):
        log_line(f"[SECURITY] BAD SIGNATURE rejected. len={len(body)}")
        raise HTTPException(
            status_code=400,
            detail={
                "ok": False,
                "error": {
                    "error_code": "WEBHOOK_BAD_SIGNATURE",
                    "rule_id": None,
                    "message": "invalid razorpay webhook signature",
                    "retryable": False,
                },
            },
        )

    # ---- PHASE 1: Idempotency (duplicate -> ack 200, NO-OP) ----
    event_id = x_razorpay_event_id.strip()
    if not event_id:
        event_id = "no-header-" + hashlib.sha256(body).hexdigest()[:16]

    if event_id in processed_event_ids:
        log_line(f"[DUPLICATE] {event_id} already processed -> ack 200, no-op")
        return {"status": "ok", "duplicate": True, "event_id": event_id}

    # Do NOT mark as seen before persistence — if DB fails, retry must be allowed

    # ---- PHASE 2: Parse payload ----
    try:
        event = json.loads(body)
    except Exception as e:
        raise HTTPException(
            status_code=400,
            detail={
                "ok": False,
                "error": {
                    "error_code": "WEBHOOK_MALFORMED_JSON",
                    "rule_id": None,
                    "message": f"malformed json: {str(e)}",
                    "retryable": False,
                },
            },
        )

    event_name = event.get("event", "unknown")
    payment = (
        event.get("payload", {}).get("payment", {}).get("entity", {})
        or event.get("payload", {}).get("payment_link", {}).get("entity", {})
    )
    order_id = payment.get("order_id", "no-order")
    payment_id = payment.get("id", "")
    amount = payment.get("amount", 0)
    status = payment.get("status", "unknown")

    # ---- PERSIST: the event hits disk before any state mutation ----
    # If persistence fails, do NOT mark as seen — allow Razorpay retry
    try:
        store.execute(
            "INSERT OR IGNORE INTO webhook_events "
            "(event_id, event_type, order_id, payment_id, amount_paise, status, "
            " received_at, processing_state) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (event_id, event_name, order_id, payment_id, amount, status,
             int(time.time()), RECEIVED)
        )
    except Exception as e:
        log_line(f"[PERSIST-FAIL] event {event_id} not persisted: {e} — will allow retry")
        raise HTTPException(
            status_code=503,
            detail={
                "ok": False,
                "error": {
                    "error_code": "PERSISTENCE_FAILED",
                    "message": f"failed to persist webhook event: {e}",
                    "retryable": True,
                },
            },
        )

    # ---- PHASE 3: Update ledger (hierarchy enforcement) ----
    first_event = order_id not in payment_ledger
    if first_event:
        payment_ledger[order_id] = {
            "order_id": order_id,
            "payment_id": payment_id,
            "status": status,
            "amount_paise": amount,
            "events": [],
            "last_event_id": event_id,
        }

    entry = payment_ledger[order_id]
    if payment_id and not entry.get("payment_id"):
        entry["payment_id"] = payment_id

    entry["events"].append({
        "event": event_name,
        "event_id": event_id,
        "payment_id": payment_id,
        "status": status,
        "ts": datetime.datetime.now().isoformat(),
    })

    new_rank = STATUS_RANK.get(status, -1)
    old_rank = STATUS_RANK.get(entry["status"], -1)

    # Only an event that moves the ledger forward may touch the order row;
    # a late capture must not undo a refund.
    advanced = first_event or new_rank > old_rank
    if new_rank > old_rank:
        entry["status"] = status
        entry["amount_paise"] = amount
        entry["last_event_id"] = event_id
        log_line(
            f"[LEDGER] {order_id} -> {status} (Rs {amount/100:,.2f}) event={event_name} id={event_id}"
        )
    else:
        log_line(
            f"[LEDGER-SKIP] {order_id} {event_name} (stale, current={entry['status']})"
        )

    # ---- PHASE 4: Audit Chain append on payment.captured ----
    if advanced and status == "refunded":
        try:
            store.execute(
                "UPDATE orders SET status = ? WHERE order_id = ?",
                (status, order_id)
            )
        except Exception as e:
            log_line(f"[DB-WARN] failed to update order status: {e}")

    if event_name == "payment.captured" or status == "captured":
        # A capture for a different amount than the order was approved for
        # is not a payment of that order: park it for reconciliation, the
        # same verdict payment_state.reconcile_order gives on a mismatch.
        order_status, audit_event = status, "payment_captured"
        order = store.query_one(
            "SELECT amount_paise FROM orders WHERE order_id = ?", (order_id,))
        if order is not None and order["amount_paise"] != amount:
            order_status, audit_event = "NEEDS_RECONCILIATION", "payment_amount_mismatch"
            log_line(f"[AMOUNT-MISMATCH] {order_id} expected {order['amount_paise']} "
                     f"paise, captured {amount} paise -> NEEDS_RECONCILIATION")
        # PERSIST: reflect capture onto the durable order row. The audit
        # below still runs for a stale event, so a retry after a failed
        # append is recorded.
        try:
            if advanced:
                store.execute(
                    "UPDATE orders SET status = ? WHERE order_id = ?",
                    (order_status, order_id)
                )
        except Exception as e:
            log_line(f"[DB-WARN] failed to update order status: {e}")
        try:
            audit_chain.append(
                "webhook",
                audit_event,
                {
                    "order_id": order_id,
                    "payment_id": payment_id,
                    "amount_paise": amount,
                    "expected_amount_paise": order["amount_paise"] if order else None,
                    "event_id": event_id,
                },
            )
        except Exception as e:
            log_line(f"[AUDIT-FAIL] failed to append payment_captured to chain: {e} — failing closed")
            raise HTTPException(
                status_code=503,
                detail={
                    "ok": False,
                    "error": {
                        "error_code": "AUDIT_APPEND_FAILED",
                        "message": f"captured payment not durably audited: {e}",
                        "retryable": True,
                    },
                },
            )

    # ---- PHASE 5: commit the lifecycle ------------------------------
    # Persistence, ledger application and audit have all succeeded. Only
    # now does the event become durably "processed": the APPLIED marker is
    # what a future boot trusts, not the mere existence of the row.
    store.execute(
        "UPDATE webhook_events SET processing_state = ?, applied_at = ? "
        "WHERE event_id = ?",
        (APPLIED, int(time.time()), event_id),
    )
    processed_event_ids.add(event_id)
    return {"status": "ok", "event_id": event_id, "event": event_name,
            "order_id": order_id, "processing_state": APPLIED}


@router.get("/webhook/pending")
def webhook_pending():
    """Events persisted but not yet applied — the crash-window surface."""
    stuck = pending_events()
    return {"pending_count": len(stuck), "pending": stuck,
            "applied_count": len(processed_event_ids),
            "lifecycle": [RECEIVED, APPLIED]}


@router.get("/ledger")
def get_ledger():
    return payment_ledger


STRIPE_SIGNATURE_TOLERANCE_SECONDS = 300


def _verify_stripe_signature(
    body: bytes,
    sig_header: str,
    secret: str,
    *,
    now: float | None = None,
    tolerance_seconds: int = STRIPE_SIGNATURE_TOLERANCE_SECONDS,
) -> bool:
    """Verify Stripe's `Stripe-Signature: t=...,v1=...` header on the raw body."""
    if not sig_header or not secret:
        return False
    t_str: str | None = None
    v1_sigs: list[str] = []
    for part in sig_header.split(","):
        item = part.strip()
        if "=" not in item:
            continue
        k, v = item.split("=", 1)
        k = k.strip()
        v = v.strip()
        if k == "t" and t_str is None:
            t_str = v
        elif k == "v1" and v:
            v1_sigs.append(v)
    if not t_str or not v1_sigs:
        return False
    try:
        ts = int(t_str)
    except ValueError:
        return False
    current = time.time() if now is None else now
    if abs(current - ts) > tolerance_seconds:
        return False
    signed_payload = f"{t_str}.".encode() + body
    expected = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest().encode("ascii")
    return any(hmac.compare_digest(expected, sig.encode("utf-8")) for sig in v1_sigs)


def _persist_webhook_event(
    event_id: str,
    event_name: str,
    order_id: str,
    payment_id: str,
    amount: int,
    status: str,
) -> None:
    try:
        store.execute(
            "INSERT OR IGNORE INTO webhook_events "
            "(event_id, event_type, order_id, payment_id, amount_paise, status, "
            " received_at, processing_state) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (event_id, event_name, order_id, payment_id, amount, status,
             int(time.time()), RECEIVED),
        )
    except Exception as e:
        log_line(f"[PERSIST-FAIL] event {event_id} not persisted: {e} — will allow retry")
        raise HTTPException(
            status_code=503,
            detail={
                "ok": False,
                "error": {
                    "error_code": "PERSISTENCE_FAILED",
                    "message": f"failed to persist webhook event: {e}",
                    "retryable": True,
                },
            },
        )


def _mark_event_applied(event_id: str) -> None:
    store.execute(
        "UPDATE webhook_events SET processing_state = ?, applied_at = ? "
        "WHERE event_id = ?",
        (APPLIED, int(time.time()), event_id),
    )
    processed_event_ids.add(event_id)


@router.post("/webhook/stripe")
async def stripe_webhook(
    request: Request,
    stripe_signature: str = Header(default="", alias="Stripe-Signature"),
):
    """Stripe test-mode webhook receiver.

    Security & correctness invariants:
    - Fails closed (503) when STRIPE_WEBHOOK_SECRET is unset or a placeholder.
    - Verifies Stripe-Signature HMAC-SHA256 + timestamp tolerance on raw body
      before json.loads().
    - Refuses `"livemode": true` payloads (400).
    - Handles `payment_intent.created`, `payment_intent.amount_capturable_updated`,
      `payment_intent.succeeded`, and `charge.refunded` only (ignores
      `charge.refund.updated` / `refund.updated` and other event types).
    - Never creates unknown orders; parks partial refunds and capture/refund
      amount mismatches in `NEEDS_RECONCILIATION`.
    """
    from ..config import is_placeholder

    webhook_secret = os.environ.get("STRIPE_WEBHOOK_SECRET", "")
    if not webhook_secret or is_placeholder(webhook_secret):
        log_line("[SECURITY] STRIPE_WEBHOOK_SECRET missing — failing closed (503)")
        raise HTTPException(
            status_code=503,
            detail={
                "ok": False,
                "error": {
                    "error_code": "WEBHOOK_SECRET_MISSING",
                    "message": "stripe webhook secret not configured — failing closed",
                    "retryable": False,
                },
            },
        )

    body = await request.body()
    if not _verify_stripe_signature(body, stripe_signature, webhook_secret):
        log_line(f"[SECURITY] BAD STRIPE SIGNATURE rejected. len={len(body)}")
        raise HTTPException(
            status_code=400,
            detail={
                "ok": False,
                "error": {
                    "error_code": "WEBHOOK_BAD_SIGNATURE",
                    "rule_id": None,
                    "message": "invalid stripe webhook signature",
                    "retryable": False,
                },
            },
        )

    try:
        event = json.loads(body)
    except Exception as e:
        raise HTTPException(
            status_code=400,
            detail={
                "ok": False,
                "error": {
                    "error_code": "WEBHOOK_MALFORMED_JSON",
                    "rule_id": None,
                    "message": f"malformed json: {str(e)}",
                    "retryable": False,
                },
            },
        )

    if not isinstance(event, dict):
        raise HTTPException(
            status_code=400,
            detail={
                "ok": False,
                "error": {
                    "error_code": "WEBHOOK_MALFORMED_JSON",
                    "rule_id": None,
                    "message": "stripe webhook payload must be a JSON object",
                    "retryable": False,
                },
            },
        )

    if event.get("livemode") is not False:
        log_line("[SECURITY] Stripe webhook refused: livemode must be boolean false")
        raise HTTPException(
            status_code=400,
            detail={
                "ok": False,
                "error": {
                    "error_code": "WEBHOOK_LIVEMODE_REFUSED",
                    "rule_id": None,
                    "message": "stripe webhooks require livemode=false; live or unspecified events are refused",
                    "retryable": False,
                },
            },
        )

    event_id = str(event.get("id") or "").strip()
    if not event_id:
        event_id = "stripe-no-id-" + hashlib.sha256(body).hexdigest()[:16]

    if event_id in processed_event_ids:
        log_line(f"[DUPLICATE] {event_id} already processed -> ack 200, no-op")
        return {"status": "ok", "duplicate": True, "event_id": event_id}

    event_name = str(event.get("type") or "unknown")
    obj = (event.get("data") or {}).get("object") or {}
    if not isinstance(obj, dict):
        obj = {}

    supported_map = {
        "payment_intent.created": "created",
        "payment_intent.amount_capturable_updated": "authorized",
        "payment_intent.succeeded": "captured",
        "charge.refunded": "refunded",
    }
    if event_name not in supported_map:
        _persist_webhook_event(event_id, event_name, "no-order", "", 0, "ignored")
        _mark_event_applied(event_id)
        return {
            "status": "ok",
            "ignored": True,
            "event_id": event_id,
            "event": event_name,
            "processing_state": APPLIED,
        }

    target_status = supported_map[event_name]
    if event_name == "charge.refunded":
        order_id = str(obj.get("payment_intent") or "").strip()
        payment_id = str(obj.get("id") or "").strip()
        charge_amount = int(obj["amount"]) if obj.get("amount") is not None else 0
        amount = int(obj["amount_refunded"]) if obj.get("amount_refunded") is not None else 0
    else:
        order_id = str(obj.get("id") or "").strip()
        payment_id = order_id
        if event_name == "payment_intent.succeeded":
            raw_amt = obj.get("amount_received") if obj.get("amount_received") is not None else obj.get("amount")
            amount = int(raw_amt) if raw_amt is not None else 0
        elif event_name == "payment_intent.amount_capturable_updated":
            raw_amt = obj.get("amount_capturable") if obj.get("amount_capturable") is not None else obj.get("amount")
            amount = int(raw_amt) if raw_amt is not None else 0
        else:
            amount = int(obj["amount"]) if obj.get("amount") is not None else 0
        charge_amount = amount

    # Never create unknown orders from inbound webhooks.
    order = (
        store.query_one(
            "SELECT order_id, amount_paise, status FROM orders WHERE order_id = ?",
            (order_id,),
        )
        if order_id
        else None
    )
    if order is None:
        log_line(f"[STRIPE-UNKNOWN-ORDER] ignoring {event_name} for unknown order {order_id!r}")
        _persist_webhook_event(event_id, event_name, "no-order", payment_id, amount, "ignored")
        _mark_event_applied(event_id)
        return {
            "status": "ok",
            "ignored": True,
            "reason": "unknown_order",
            "event_id": event_id,
            "event": event_name,
            "order_id": order_id,
            "processing_state": APPLIED,
        }

    expected_amount = int(order["amount_paise"])
    current_order_status = str(order["status"] or "created")

    is_partial_or_mismatch_refund = (
        event_name == "charge.refunded"
        and (amount <= 0 or amount != charge_amount or amount != expected_amount)
    )
    is_full_valid_refund = (
        event_name == "charge.refunded" and not is_partial_or_mismatch_refund
    )
    is_capture_mismatch = (
        event_name == "payment_intent.succeeded"
        and amount != expected_amount
    )

    # Durable state transition rules grounded in the `orders` table (survives restarts):
    # - `refunded` is final: no late event (capture, authorization, or partial refund)
    #   may overwrite it or raise a false reconciliation alert.
    # - `NEEDS_RECONCILIATION` transitions ONLY to `refunded` on a full valid refund;
    #   any other late event keeps the order parked in `NEEDS_RECONCILIATION`.
    if current_order_status == "refunded":
        _persist_webhook_event(event_id, event_name, order_id, payment_id, amount, "ignored")
        _mark_event_applied(event_id)
        return {
            "status": "ok",
            "event_id": event_id,
            "event": event_name,
            "order_id": order_id,
            "order_status": "refunded",
            "processing_state": APPLIED,
        }

    if current_order_status == "NEEDS_RECONCILIATION" and not is_full_valid_refund:
        _persist_webhook_event(event_id, event_name, order_id, payment_id, amount, "NEEDS_RECONCILIATION")
        _mark_event_applied(event_id)
        return {
            "status": "ok",
            "event_id": event_id,
            "event": event_name,
            "order_id": order_id,
            "order_status": "NEEDS_RECONCILIATION",
            "processing_state": APPLIED,
        }

    persisted_status = (
        "NEEDS_RECONCILIATION"
        if (is_partial_or_mismatch_refund or is_capture_mismatch)
        else target_status
    )
    _persist_webhook_event(event_id, event_name, order_id, payment_id, amount, persisted_status)

    if is_partial_or_mismatch_refund or is_capture_mismatch:
        audit_event = (
            "payment_refund_mismatch" if is_partial_or_mismatch_refund else "payment_amount_mismatch"
        )
        log_line(
            f"[STRIPE-RECONCILE] {order_id} {event_name} amount={amount} "
            f"expected={expected_amount} charge={charge_amount} -> NEEDS_RECONCILIATION"
        )
        try:
            audit_chain.append(
                "webhook",
                audit_event,
                {
                    "provider": "stripe_test",
                    "order_id": order_id,
                    "payment_id": payment_id,
                    "amount_paise": amount,
                    "expected_amount_paise": expected_amount,
                    "charge_amount_paise": charge_amount,
                    "event_id": event_id,
                },
            )
        except Exception as e:
            log_line(f"[AUDIT-FAIL] failed to append {audit_event} to chain: {e} — failing closed")
            raise HTTPException(
                status_code=503,
                detail={
                    "ok": False,
                    "error": {
                        "error_code": "AUDIT_APPEND_FAILED",
                        "message": f"webhook mismatch not durably audited: {e}",
                        "retryable": True,
                    },
                },
            )
        try:
            store.execute(
                "UPDATE orders SET status = ? WHERE order_id = ?",
                ("NEEDS_RECONCILIATION", order_id),
            )
        except Exception as e:
            log_line(f"[DB-WARN] failed to update order status: {e}")
        _mark_event_applied(event_id)
        return {
            "status": "ok",
            "event_id": event_id,
            "event": event_name,
            "order_id": order_id,
            "order_status": "NEEDS_RECONCILIATION",
            "processing_state": APPLIED,
        }

    # Append to the audit chain BEFORE mutating payment_ledger or orders so a
    # 503 audit failure leaves state untouched and a retry completes cleanly.
    if target_status in ("captured", "refunded"):
        audit_event = "payment_captured" if target_status == "captured" else "payment_refunded"
        try:
            audit_chain.append(
                "webhook",
                audit_event,
                {
                    "provider": "stripe_test",
                    "order_id": order_id,
                    "payment_id": payment_id,
                    "amount_paise": amount,
                    "expected_amount_paise": expected_amount,
                    "event_id": event_id,
                },
            )
        except Exception as e:
            log_line(f"[AUDIT-FAIL] failed to append {audit_event} to chain: {e} — failing closed")
            raise HTTPException(
                status_code=503,
                detail={
                    "ok": False,
                    "error": {
                        "error_code": "AUDIT_APPEND_FAILED",
                        "message": f"stripe {audit_event} not durably audited: {e}",
                        "retryable": True,
                    },
                },
            )

    # Advance in-memory payment ledger and durable order status monotonically
    # using the DB status as authority (so restarts cannot regress state).
    first_event = order_id not in payment_ledger
    if first_event:
        payment_ledger[order_id] = {
            "order_id": order_id,
            "payment_id": payment_id,
            "status": current_order_status if current_order_status in STATUS_RANK else target_status,
            "amount_paise": amount,
            "events": [],
            "last_event_id": event_id,
        }
    entry = payment_ledger[order_id]
    if payment_id and not entry.get("payment_id"):
        entry["payment_id"] = payment_id
    entry["events"].append({
        "event": event_name,
        "event_id": event_id,
        "payment_id": payment_id,
        "status": target_status,
        "ts": datetime.datetime.now().isoformat(),
    })
    new_rank = STATUS_RANK.get(target_status, -1)
    db_rank = STATUS_RANK.get(current_order_status, -1)
    ledger_rank = STATUS_RANK.get(entry["status"], -1)
    effective_rank = max(db_rank, ledger_rank)
    advanced = (current_order_status == "NEEDS_RECONCILIATION" and is_full_valid_refund) or (
        new_rank > effective_rank
    )
    if advanced:
        entry["status"] = target_status
        entry["amount_paise"] = amount
        entry["last_event_id"] = event_id
        log_line(
            f"[STRIPE-LEDGER] {order_id} -> {target_status} (Rs {amount/100:,.2f}) "
            f"event={event_name} id={event_id}"
        )

    if advanced and target_status in ("authorized", "captured", "refunded"):
        try:
            store.execute(
                "UPDATE orders SET status = ? WHERE order_id = ?",
                (target_status, order_id),
            )
        except Exception as e:
            log_line(f"[DB-WARN] failed to update order status: {e}")

    _mark_event_applied(event_id)
    return {
        "status": "ok",
        "event_id": event_id,
        "event": event_name,
        "order_id": order_id,
        "processing_state": APPLIED,
    }
