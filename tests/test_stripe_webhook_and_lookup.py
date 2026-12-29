"""Offline tests for POST /webhook/stripe, /tools/check_payment for pi_ IDs,
quote-bounded >500 PaymentIntent lookup, and DB-restore double-pay prevention (#141 PR 2).
"""
from __future__ import annotations

import hashlib
import hmac
import importlib
import json
import sqlite3
import time
from typing import Any

from fastapi.testclient import TestClient

from apps.api import execution_provider as ep
from apps.api import stripe_client as sc
from apps.api.audit import chain
from apps.api.store import db as store

# Dynamically constructed so source contains no literal credential-shaped strings.
FAKE_TEST_KEY = "sk_" + "test_" + "offline_pr2_key_0002"
FAKE_WEBHOOK_SECRET = "whsec_" + "offline_pr2_webhook_secret_0002"


def _sign_stripe(body: bytes, secret: str, ts: int | None = None) -> str:
    t = int(time.time()) if ts is None else ts
    sig = hmac.new(secret.encode("utf-8"), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={t},v1={sig}"


def _insert_order(order_id: str, amount_paise: int, status: str = "created") -> None:
    store.execute(
        "INSERT OR REPLACE INTO orders "
        "(order_id, idempotency_key, amount_paise, status, quote_id, "
        " mission_id, proposal_hash, approve_seq, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (order_id, f"idem-{order_id}", amount_paise, status, f"q-{order_id}",
         f"m-{order_id}", "a" * 64, 1, int(time.time())),
    )


def _post_stripe_event(client: TestClient, event: dict[str, Any], *, secret: str = FAKE_WEBHOOK_SECRET, ts: int | None = None, sig_override: str | None = None):
    raw = json.dumps(event).encode("utf-8")
    sig = sig_override if sig_override is not None else _sign_stripe(raw, secret, ts=ts)
    return client.post(
        "/webhook/stripe",
        content=raw,
        headers={"Stripe-Signature": sig, "Content-Type": "application/json"},
    )


def test_stripe_webhook_fails_closed_on_missing_secret_bad_sig_and_livemode(monkeypatch):
    from apps.api.main import app

    client = TestClient(app)
    event = {
        "id": "evt_sec_1",
        "type": "payment_intent.succeeded",
        "livemode": False,
        "data": {"object": {"id": "pi_sec_1", "amount": 50000, "amount_received": 50000}},
    }

    # Missing secret -> 503
    monkeypatch.delenv("STRIPE_WEBHOOK_SECRET", raising=False)
    r = _post_stripe_event(client, event)
    assert r.status_code == 503
    assert r.json()["detail"]["error"]["error_code"] == "WEBHOOK_SECRET_MISSING"

    # Placeholder secret -> 503
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_xxxxxxxx")
    r = _post_stripe_event(client, event)
    assert r.status_code == 503

    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", FAKE_WEBHOOK_SECRET)

    # Bad signature -> 400
    r = _post_stripe_event(client, event, sig_override="t=12345,v1=deadbeef")
    assert r.status_code == 400
    assert r.json()["detail"]["error"]["error_code"] == "WEBHOOK_BAD_SIGNATURE"

    # Expired timestamp (> 300s old) -> 400
    r = _post_stripe_event(client, event, ts=int(time.time()) - 600)
    assert r.status_code == 400
    assert r.json()["detail"]["error"]["error_code"] == "WEBHOOK_BAD_SIGNATURE"

    # Non-ASCII signature must return False / 400, never 500
    from apps.api.webhook import receiver

    non_ascii_sig = f"t={int(time.time())},v1=caf\u00e9"
    assert receiver._verify_stripe_signature(json.dumps(event).encode(), non_ascii_sig, FAKE_WEBHOOK_SECRET) is False
    r = client.post(
        "/webhook/stripe",
        content=json.dumps(event).encode(),
        headers={b"Stripe-Signature": non_ascii_sig.encode("latin-1"), b"Content-Type": b"application/json"},
    )
    assert r.status_code == 400
    assert r.json()["detail"]["error"]["error_code"] == "WEBHOOK_BAD_SIGNATURE"

    # livemode must be strictly boolean false (True, "true", or missing are all refused with 400)
    for bad_live in (
        {**event, "id": "evt_live_1", "livemode": True},
        {**event, "id": "evt_live_2", "livemode": "true"},
        {k: v for k, v in event.items() if k != "livemode"},
    ):
        r = _post_stripe_event(client, bad_live)
        assert r.status_code == 400
        assert r.json()["detail"]["error"]["error_code"] == "WEBHOOK_LIVEMODE_REFUSED"


def test_stripe_webhook_out_of_order_and_zero_amount_received(monkeypatch):
    """Verify DB-backed transition rules under out-of-order Stripe delivery."""
    from apps.api.main import app

    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", FAKE_WEBHOOK_SECRET)
    client = TestClient(app)

    # Row 1: partial refund of 400, then late capture of 1000 -> stays NEEDS_RECONCILIATION
    _insert_order("pi_ooo_1", 1000, status="created")
    r1 = _post_stripe_event(
        client,
        {
            "id": "evt_ooo_1a",
            "type": "charge.refunded",
            "livemode": False,
            "data": {"object": {"id": "ch_ooo_1", "payment_intent": "pi_ooo_1", "amount": 1000, "amount_refunded": 400}},
        },
    )
    assert r1.status_code == 200
    assert store.query_one("SELECT status FROM orders WHERE order_id = ?", ("pi_ooo_1",))["status"] == "NEEDS_RECONCILIATION"

    r2 = _post_stripe_event(
        client,
        {
            "id": "evt_ooo_1b",
            "type": "payment_intent.succeeded",
            "livemode": False,
            "data": {"object": {"id": "pi_ooo_1", "amount": 1000, "amount_received": 1000}},
        },
    )
    assert r2.status_code == 200
    assert store.query_one("SELECT status FROM orders WHERE order_id = ?", ("pi_ooo_1",))["status"] == "NEEDS_RECONCILIATION"

    # Row 2: capture of 900 (mismatch), then late authorization of 1000 -> stays NEEDS_RECONCILIATION
    _insert_order("pi_ooo_2", 1000, status="created")
    _post_stripe_event(
        client,
        {
            "id": "evt_ooo_2a",
            "type": "payment_intent.succeeded",
            "livemode": False,
            "data": {"object": {"id": "pi_ooo_2", "amount": 900, "amount_received": 900}},
        },
    )
    assert store.query_one("SELECT status FROM orders WHERE order_id = ?", ("pi_ooo_2",))["status"] == "NEEDS_RECONCILIATION"
    _post_stripe_event(
        client,
        {
            "id": "evt_ooo_2b",
            "type": "payment_intent.amount_capturable_updated",
            "livemode": False,
            "data": {"object": {"id": "pi_ooo_2", "amount": 1000, "amount_capturable": 1000}},
        },
    )
    assert store.query_one("SELECT status FROM orders WHERE order_id = ?", ("pi_ooo_2",))["status"] == "NEEDS_RECONCILIATION"

    # Row 3: capture 1000 -> full refund 1000 -> late partial refund 400 -> stays refunded (final)
    _insert_order("pi_ooo_3", 1000, status="created")
    _post_stripe_event(
        client,
        {
            "id": "evt_ooo_3a",
            "type": "payment_intent.succeeded",
            "livemode": False,
            "data": {"object": {"id": "pi_ooo_3", "amount": 1000, "amount_received": 1000}},
        },
    )
    _post_stripe_event(
        client,
        {
            "id": "evt_ooo_3b",
            "type": "charge.refunded",
            "livemode": False,
            "data": {"object": {"id": "ch_ooo_3", "payment_intent": "pi_ooo_3", "amount": 1000, "amount_refunded": 1000}},
        },
    )
    assert store.query_one("SELECT status FROM orders WHERE order_id = ?", ("pi_ooo_3",))["status"] == "refunded"
    _post_stripe_event(
        client,
        {
            "id": "evt_ooo_3c",
            "type": "charge.refunded",
            "livemode": False,
            "data": {"object": {"id": "ch_ooo_3", "payment_intent": "pi_ooo_3", "amount": 1000, "amount_refunded": 400}},
        },
    )
    assert store.query_one("SELECT status FROM orders WHERE order_id = ?", ("pi_ooo_3",))["status"] == "refunded"

    # Full refund resolves NEEDS_RECONCILIATION -> refunded
    _insert_order("pi_ooo_4", 1000, status="captured")
    _post_stripe_event(
        client,
        {
            "id": "evt_ooo_4a",
            "type": "charge.refunded",
            "livemode": False,
            "data": {"object": {"id": "ch_ooo_4", "payment_intent": "pi_ooo_4", "amount": 1000, "amount_refunded": 400}},
        },
    )
    assert store.query_one("SELECT status FROM orders WHERE order_id = ?", ("pi_ooo_4",))["status"] == "NEEDS_RECONCILIATION"
    _post_stripe_event(
        client,
        {
            "id": "evt_ooo_4b",
            "type": "charge.refunded",
            "livemode": False,
            "data": {"object": {"id": "ch_ooo_4", "payment_intent": "pi_ooo_4", "amount": 1000, "amount_refunded": 1000}},
        },
    )
    assert store.query_one("SELECT status FROM orders WHERE order_id = ?", ("pi_ooo_4",))["status"] == "refunded"

    # amount_received: 0 must NOT fall back to amount (1000)
    _insert_order("pi_zero_1", 1000, status="created")
    _post_stripe_event(
        client,
        {
            "id": "evt_zero_1",
            "type": "payment_intent.succeeded",
            "livemode": False,
            "data": {"object": {"id": "pi_zero_1", "amount": 1000, "amount_received": 0}},
        },
    )
    assert store.query_one("SELECT status FROM orders WHERE order_id = ?", ("pi_zero_1",))["status"] == "NEEDS_RECONCILIATION"


def test_stripe_webhook_lifecycle_unknown_orders_and_mismatch_parking(monkeypatch):
    from apps.api.main import app
    from apps.api.webhook import receiver

    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", FAKE_WEBHOOK_SECRET)
    client = TestClient(app)

    # 1. Unknown order is ignored and never created
    r_unk = _post_stripe_event(
        client,
        {
            "id": "evt_unk_1",
            "type": "payment_intent.succeeded",
            "livemode": False,
            "data": {"object": {"id": "pi_unknown_999", "amount": 50000, "amount_received": 50000}},
        },
    )
    assert r_unk.status_code == 200
    assert r_unk.json()["ignored"] is True
    assert r_unk.json()["reason"] == "unknown_order"
    assert store.query_one("SELECT order_id FROM orders WHERE order_id = ?", ("pi_unknown_999",)) is None
    assert "pi_unknown_999" not in receiver.payment_ledger

    # 2. Unsupported refund event (charge.refund.updated) is ignored
    _insert_order("pi_known_1", 100000)
    r_ign = _post_stripe_event(
        client,
        {
            "id": "evt_ign_1",
            "type": "charge.refund.updated",
            "livemode": False,
            "data": {"object": {"id": "re_1", "payment_intent": "pi_known_1", "amount": 100000}},
        },
    )
    assert r_ign.status_code == 200
    assert r_ign.json()["ignored"] is True
    assert store.query_one("SELECT status FROM orders WHERE order_id = ?", ("pi_known_1",))["status"] == "created"

    # 3. Exact payment_intent.succeeded marks captured + duplicate is no-op
    cap_ev = {
        "id": "evt_cap_1",
        "type": "payment_intent.succeeded",
        "livemode": False,
        "data": {"object": {"id": "pi_known_1", "amount": 100000, "amount_received": 100000}},
    }
    r_cap = _post_stripe_event(client, cap_ev)
    assert r_cap.status_code == 200
    assert store.query_one("SELECT status FROM orders WHERE order_id = ?", ("pi_known_1",))["status"] == "captured"
    r_dup = _post_stripe_event(client, cap_ev)
    assert r_dup.status_code == 200
    assert r_dup.json()["duplicate"] is True

    # 4. Full charge.refunded marks refunded; late capture cannot downgrade it
    r_ref = _post_stripe_event(
        client,
        {
            "id": "evt_ref_full_1",
            "type": "charge.refunded",
            "livemode": False,
            "data": {
                "object": {
                    "id": "ch_1",
                    "payment_intent": "pi_known_1",
                    "amount": 100000,
                    "amount_refunded": 100000,
                }
            },
        },
    )
    assert r_ref.status_code == 200
    assert store.query_one("SELECT status FROM orders WHERE order_id = ?", ("pi_known_1",))["status"] == "refunded"

    r_late = _post_stripe_event(
        client,
        {
            "id": "evt_late_cap_1",
            "type": "payment_intent.succeeded",
            "livemode": False,
            "data": {"object": {"id": "pi_known_1", "amount": 100000, "amount_received": 100000}},
        },
    )
    assert r_late.status_code == 200
    assert store.query_one("SELECT status FROM orders WHERE order_id = ?", ("pi_known_1",))["status"] == "refunded"

    # 5. Partial refund parks order in NEEDS_RECONCILIATION
    _insert_order("pi_partial_1", 100000, status="captured")
    r_part = _post_stripe_event(
        client,
        {
            "id": "evt_ref_partial_1",
            "type": "charge.refunded",
            "livemode": False,
            "data": {
                "object": {
                    "id": "ch_part_1",
                    "payment_intent": "pi_partial_1",
                    "amount": 100000,
                    "amount_refunded": 40000,
                }
            },
        },
    )
    assert r_part.status_code == 200
    assert r_part.json()["order_status"] == "NEEDS_RECONCILIATION"
    assert (
        store.query_one("SELECT status FROM orders WHERE order_id = ?", ("pi_partial_1",))["status"]
        == "NEEDS_RECONCILIATION"
    )

    # 6. Capture amount mismatch parks order in NEEDS_RECONCILIATION
    _insert_order("pi_mismatch_1", 100000, status="created")
    r_mis = _post_stripe_event(
        client,
        {
            "id": "evt_cap_mismatch_1",
            "type": "payment_intent.succeeded",
            "livemode": False,
            "data": {"object": {"id": "pi_mismatch_1", "amount": 90000, "amount_received": 90000}},
        },
    )
    assert r_mis.status_code == 200
    assert r_mis.json()["order_status"] == "NEEDS_RECONCILIATION"
    assert (
        store.query_one("SELECT status FROM orders WHERE order_id = ?", ("pi_mismatch_1",))["status"]
        == "NEEDS_RECONCILIATION"
    )


def test_check_payment_routes_pi_ids_to_stripe(monkeypatch):
    from apps.api import tools
    from apps.api.main import app

    tools.orders["pi_check_1"] = {
        "order_id": "pi_check_1",
        "amount_paise": 75000,
        "status": "created",
    }
    monkeypatch.setattr(
        sc,
        "fetch_payment_intent",
        lambda pi_id, **kw: {
            "id": pi_id,
            "amount": 75000,
            "currency": "inr",
            "status": "succeeded",
            "metadata": {},
        },
    )
    client = TestClient(app)
    r = client.get("/tools/check_payment/pi_check_1")
    assert r.status_code == 200
    body = r.json()
    assert body["provider"] == ep.STRIPE_TEST
    assert body["status"] == "captured"
    assert body["paid"] is True


class _InMemoryStripeHttp:
    """Fake Stripe HTTP server that supports created[gte] filtering and can
    forget idempotency keys to simulate a post-restore / post-24h retry.
    """

    def __init__(self, *, old_intents_count: int = 0, old_ts: int = 1600000000):
        self.intents: list[dict[str, Any]] = []
        self.idempotency_map: dict[str, dict[str, Any]] = {}
        self.post_count = 0
        self.get_params: list[dict[str, Any]] = []
        for i in range(old_intents_count):
            self.intents.append(
                {
                    "id": f"pi_old_{i}",
                    "object": "payment_intent",
                    "amount": 1000,
                    "currency": "inr",
                    "status": "succeeded",
                    "created": old_ts + i,
                    "metadata": {"proposal_hash": f"old_{i}", "execution_id": f"old_exec_{i}"},
                }
            )

    def forget_idempotency_keys(self) -> None:
        self.idempotency_map.clear()

    def post(self, url: str, *, data: dict[str, Any], headers: dict[str, str], timeout: int):
        idem = headers.get("Idempotency-Key")
        if idem and idem in self.idempotency_map:
            return _SimpleResp(200, self.idempotency_map[idem])
        self.post_count += 1
        meta = {
            k[len("metadata["):-1]: v
            for k, v in data.items()
            if k.startswith("metadata[") and k.endswith("]")
        }
        pi = {
            "id": f"pi_mem_{self.post_count}",
            "object": "payment_intent",
            "amount": int(data["amount"]),
            "currency": data["currency"],
            "status": "requires_payment_method",
            "created": int(time.time()),
            "metadata": meta,
        }
        # Stripe lists newest first
        self.intents.insert(0, pi)
        if idem:
            self.idempotency_map[idem] = pi
        return _SimpleResp(200, pi)

    def get(self, url: str, *, params: dict[str, Any] | None = None, headers: dict[str, str], timeout: int):
        params = dict(params or {})
        self.get_params.append(params)
        limit = int(params.get("limit", 100))
        created_gte = params.get("created[gte]")
        starting_after = params.get("starting_after")

        filtered = [
            pi for pi in self.intents
            if created_gte is None or int(pi["created"]) >= int(created_gte)
        ]
        if starting_after:
            ids = [pi["id"] for pi in filtered]
            if starting_after in ids:
                filtered = filtered[ids.index(starting_after) + 1:]
        page = filtered[:limit]
        has_more = len(filtered) > limit
        return _SimpleResp(200, {"data": page, "has_more": has_more})


class _SimpleResp:
    def __init__(self, status_code: int, payload: dict[str, Any]):
        self.status_code = status_code
        self._payload = payload

    def json(self) -> dict[str, Any]:
        return self._payload


def test_stripe_restored_database_with_600_old_intents_cannot_pay_twice(monkeypatch):
    """Restoring a DB backup on a Stripe account with >500 older PaymentIntents
    must still find and adopt the existing payment via quotes.created_at - 3600
    even after Stripe forgets the idempotency key.
    """
    from apps.api import execution as ex
    from apps.api import tools
    from tests.hardening.test_hardening import _authorize, _mission, _order

    fake_stripe = _InMemoryStripeHttp(old_intents_count=600, old_ts=int(time.time()) - 86400 * 30)
    stripe_provider = ep.StripeTestProvider(api_key=FAKE_TEST_KEY, http_client=fake_stripe)
    monkeypatch.setattr(ep, "get_provider", lambda: stripe_provider)

    mid = "h-stripe-restore"
    a = _authorize(mid, _mission(mid, 300000))

    # Backdate the quote by 40 minutes before taking the DB backup so a wrong
    # lower bound (e.g. current time or execution.created_at - 300s) misses
    # the pre-restore payment and fails this test.
    forty_min_ago = int(time.time()) - 40 * 60
    store.execute(
        "UPDATE quotes SET created_at = ? WHERE quote_id = ?",
        (forty_min_ago, a["quote_id"]),
    )

    # Snapshot the DB after quote + approval, before payment execution
    backup = sqlite3.connect(":memory:")
    with sqlite3.connect(str(store._DB_PATH)) as live:
        live.backup(backup)

    # First payment succeeds and creates 1 PaymentIntent at Stripe (also 40 min old)
    s1, first = _order(a, "rs-stripe")
    assert s1 == 200
    assert first["execution_state"] == ex.EXECUTED
    assert first["order_id"] == "pi_mem_1"
    assert fake_stripe.post_count == 1
    fake_stripe.intents[0]["created"] = forty_min_ago

    # Restore DB backup AND make fake Stripe forget idempotency keys
    with sqlite3.connect(str(store._DB_PATH)) as live:
        backup.backup(live)
    fake_stripe.forget_idempotency_keys()
    fake_stripe.get_params.clear()
    chain._chain.clear()
    chain._load_from_db()
    importlib.reload(tools)
    monkeypatch.setattr(ep, "get_provider", lambda: stripe_provider)

    # Retry the exact same approval: must adopt pi_mem_1 via created[gte] lookup, NOT create pi_mem_2
    s2, second = _order(a, "rs-stripe")
    assert s2 == 200
    assert second["execution_state"] == ex.EXECUTED
    assert second["order_id"] == first["order_id"]
    assert second["adopted_from_provider"] is True
    assert fake_stripe.post_count == 1, "Stripe must have only 1 PaymentIntent, never 2"
    assert fake_stripe.get_params
    assert fake_stripe.get_params[-1].get("created[gte]") == forty_min_ago - 3600


def test_stripe_webhook_audit_failure_retry_writes_audit_and_updates_order(monkeypatch):
    """If audit_chain.append raises once (503), retrying the same Stripe event
    must still write the audit entry and update the order status cleanly.
    """
    from apps.api.main import app
    from apps.api.webhook import receiver

    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", FAKE_WEBHOOK_SECRET)
    client = TestClient(app)

    cases = [
        (
            "pi_audit_retry_mis",
            "created",
            {
                "id": "evt_audit_retry_mis",
                "type": "payment_intent.succeeded",
                "livemode": False,
                "data": {"object": {"id": "pi_audit_retry_mis", "amount": 900, "amount_received": 900}},
            },
            "NEEDS_RECONCILIATION",
            "payment_amount_mismatch",
        ),
        (
            "pi_audit_retry_part",
            "captured",
            {
                "id": "evt_audit_retry_part",
                "type": "charge.refunded",
                "livemode": False,
                "data": {
                    "object": {
                        "id": "ch_audit_retry_part",
                        "payment_intent": "pi_audit_retry_part",
                        "amount": 1000,
                        "amount_refunded": 400,
                    }
                },
            },
            "NEEDS_RECONCILIATION",
            "payment_refund_mismatch",
        ),
        (
            "pi_audit_retry_full",
            "captured",
            {
                "id": "evt_audit_retry_full",
                "type": "charge.refunded",
                "livemode": False,
                "data": {
                    "object": {
                        "id": "ch_audit_retry_full",
                        "payment_intent": "pi_audit_retry_full",
                        "amount": 1000,
                        "amount_refunded": 1000,
                    }
                },
            },
            "refunded",
            "payment_refunded",
        ),
    ]

    real_append = receiver.audit_chain.append
    for order_id, initial_status, event, expected_status, expected_audit_event in cases:
        _insert_order(order_id, 1000, status=initial_status)
        attempts = {"count": 0}

        before_chain_len = len(chain._chain)
        recorded_payloads: list[dict[str, Any]] = []

        def flaky_append(actor, action, payload, *args, _attempts=attempts, _rec=recorded_payloads, **kwargs):
            _attempts["count"] += 1
            if _attempts["count"] == 1:
                raise RuntimeError("simulated audit disk failure")
            _rec.append({"actor": actor, "action": action, "payload": payload})
            return real_append(actor, action, payload, *args, **kwargs)

        monkeypatch.setattr(receiver.audit_chain, "append", flaky_append)

        # First try: audit append fails -> 503, order row untouched, no chain entry written
        r1 = _post_stripe_event(client, event)
        assert r1.status_code == 503
        assert r1.json()["detail"]["error"]["error_code"] == "AUDIT_APPEND_FAILED"
        assert store.query_one("SELECT status FROM orders WHERE order_id = ?", (order_id,))["status"] == initial_status
        assert len(chain._chain) == before_chain_len

        # Second try (retry of same event_id): succeeds -> 200, order updated, audit entry written
        r2 = _post_stripe_event(client, event)
        assert r2.status_code == 200
        assert store.query_one("SELECT status FROM orders WHERE order_id = ?", (order_id,))["status"] == expected_status
        assert len(chain._chain) == before_chain_len + 1
        assert chain._chain[-1]["actor"] == "webhook"
        assert chain._chain[-1]["action"] == expected_audit_event
        assert len(recorded_payloads) == 1
        assert recorded_payloads[0]["payload"]["event_id"] == event["id"]

