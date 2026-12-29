"""Offline unit tests for StripeTestProvider and provider selection (issue #141, PR 1).

All HTTP calls go through an injected fake HTTP client — zero network access
and zero real Stripe credentials.
"""
from __future__ import annotations

import time
from typing import Any

import pytest
import requests

from apps.api import config as cfg_mod
from apps.api import execution_provider as ep
from apps.api.execution import AmbiguousRemoteOutcome, DefiniteRemoteFailure
from apps.api.stripe_client import StripeConfigurationError, validate_stripe_test_key

# Constructed dynamically so source files contain no literal credential-shaped strings.
FAKE_TEST_KEY = "sk_" + "test_" + "offline_unit_key_0001"
FAKE_LIVE_KEY = "sk_" + "live_" + "must_never_be_accepted_9999"
FAKE_RK_LIVE_KEY = "rk_" + "live_" + "restricted_must_refuse_8888"
FAKE_PK_TEST_KEY = "pk_" + "test_" + "publishable_must_refuse_7777"


class FakeResponse:
    def __init__(self, status_code: int, payload: Any = None, *, bad_json: bool = False):
        self.status_code = status_code
        self._payload = payload
        self._bad_json = bad_json

    def json(self) -> Any:
        if self._bad_json:
            raise ValueError("invalid JSON body")
        return self._payload


class FakeHttpClient:
    def __init__(
        self,
        *,
        post_responses: list[Any] | None = None,
        get_responses: list[Any] | None = None,
    ):
        self._post_responses = list(post_responses or [])
        self._get_responses = list(get_responses or [])
        self.post_calls: list[dict[str, Any]] = []
        self.get_calls: list[dict[str, Any]] = []

    def post(self, url: str, *, data: dict[str, Any], headers: dict[str, str], timeout: int) -> Any:
        self.post_calls.append({"url": url, "data": dict(data), "headers": dict(headers), "timeout": timeout})
        outcome = self._post_responses.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def get(self, url: str, *, params: dict[str, Any], headers: dict[str, str], timeout: int) -> Any:
        self.get_calls.append({"url": url, "params": dict(params), "headers": dict(headers), "timeout": timeout})
        outcome = self._get_responses.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _pi(
    pi_id: str,
    amount: int,
    *,
    proposal_hash: str,
    execution_id: str | None = None,
    quote_id: str | None = None,
    receipt: str = "rcpt_1",
    status: str = "requires_payment_method",
) -> dict[str, Any]:
    meta: dict[str, str] = {"proposal_hash": proposal_hash, "receipt": receipt}
    if execution_id is not None:
        meta["execution_id"] = execution_id
    if quote_id is not None:
        meta["quote_id"] = quote_id
    return {
        "id": pi_id,
        "object": "payment_intent",
        "amount": amount,
        "currency": "inr",
        "status": status,
        "created": 1700000000,
        "metadata": meta,
    }


def test_create_order_creates_payment_intent_with_metadata_and_idempotency():
    http = FakeHttpClient(
        post_responses=[
            FakeResponse(
                200,
                _pi("pi_test_123", 149900, proposal_hash="prop_abc", execution_id="exec_1", receipt="rcpt_42"),
            )
        ]
    )
    provider = ep.StripeTestProvider(api_key=FAKE_TEST_KEY, http_client=http)

    order = provider.create_order(
        amount_paise=149900,
        receipt="rcpt_42",
        notes={"proposal_hash": "prop_abc", "execution_id": "exec_1", "_internal": "never_sent"},
        idempotency_key="idem_key_1",
    )

    assert order["id"] == "pi_test_123"
    assert order["amount"] == 149900
    assert order["currency"] == "INR"
    assert order["status"] == "created"
    assert order["provider"] == ep.STRIPE_TEST
    assert order["notes"]["proposal_hash"] == "prop_abc"
    assert len(http.post_calls) == 1
    sent = http.post_calls[0]
    assert sent["url"] == "https://api.stripe.com/v1/payment_intents"
    assert sent["headers"]["Idempotency-Key"] == "idem_key_1"
    assert sent["data"]["amount"] == 149900
    assert sent["data"]["currency"] == "inr"
    assert sent["data"]["metadata[proposal_hash]"] == "prop_abc"
    assert sent["data"]["metadata[execution_id]"] == "exec_1"
    assert "metadata[_internal]" not in sent["data"]


@pytest.mark.parametrize(
    ("stripe_status", "expected"),
    [
        ("requires_payment_method", "created"),
        ("requires_confirmation", "created"),
        ("requires_action", "created"),
        ("processing", "created"),
        ("requires_capture", "authorized"),
        ("succeeded", "captured"),
        ("canceled", "failed"),
    ],
)
def test_normalize_pi_maps_stripe_status_to_sellable_vocabulary(stripe_status, expected):
    pi = _pi("pi_status_1", 25000, proposal_hash="p_stat", status=stripe_status)
    normalized = ep.StripeTestProvider._normalize_pi(pi)
    assert normalized["status"] == expected


def test_create_order_classifies_4xx_as_definite_and_409_429_5xx_or_network_as_ambiguous():
    http_4xx = FakeHttpClient(
        post_responses=[FakeResponse(400, {"error": {"code": "parameter_invalid", "message": "bad amount"}})]
    )
    p1 = ep.StripeTestProvider(api_key=FAKE_TEST_KEY, http_client=http_4xx)
    with pytest.raises(DefiniteRemoteFailure) as exc_4xx:
        p1.create_order(amount_paise=1000, receipt="r1", notes={"proposal_hash": "p1"}, idempotency_key="k1")
    assert exc_4xx.value.code == "parameter_invalid"

    for bad in (
        FakeResponse(409, {"error": {"code": "lock_timeout", "message": "idempotency conflict"}}),
        FakeResponse(429, {"error": {"code": "rate_limit", "message": "too many requests"}}),
        FakeResponse(502, {"error": {"message": "bad gateway"}}),
        requests.Timeout("read timed out"),
        requests.ConnectionError("connection reset"),
        FakeResponse(200, bad_json=True),
    ):
        http_amb = FakeHttpClient(post_responses=[bad])
        p_amb = ep.StripeTestProvider(api_key=FAKE_TEST_KEY, http_client=http_amb)
        with pytest.raises(AmbiguousRemoteOutcome):
            p_amb.create_order(amount_paise=1000, receipt="r1", notes={"proposal_hash": "p1"}, idempotency_key="k1")


def test_find_order_by_correlation_pages_and_enforces_execution_id():
    page1 = {
        "data": [
            # Same proposal_hash & amount, but DIFFERENT execution_id -> must NOT match exec_2.
            _pi("pi_exec_1", 50000, proposal_hash="prop_same", execution_id="exec_1"),
        ],
        "has_more": True,
    }
    page2 = {
        "data": [
            _pi("pi_exec_2", 50000, proposal_hash="prop_same", execution_id="exec_2"),
        ],
        "has_more": False,
    }
    http = FakeHttpClient(get_responses=[FakeResponse(200, page1), FakeResponse(200, page2)])
    provider = ep.StripeTestProvider(api_key=FAKE_TEST_KEY, http_client=http)

    found = provider.find_order_by_correlation(
        proposal_hash="prop_same",
        amount_paise=50000,
        execution_id="exec_2",
    )
    assert found is not None
    assert found["id"] == "pi_exec_2"
    assert found["status"] == "created"
    assert len(http.get_calls) == 2
    assert http.get_calls[1]["params"]["starting_after"] == "pi_exec_1"


def test_find_order_by_correlation_raises_ambiguous_on_truncated_list_or_lookup_error():
    # Truncated pagination (> _RECONCILE_MAX_PAGES with has_more=True) must NOT return None.
    pages = [
        FakeResponse(
            200,
            {"data": [_pi(f"pi_other_{i}", 1000, proposal_hash="other", execution_id=f"e_{i}")], "has_more": True},
        )
        for i in range(ep._RECONCILE_MAX_PAGES)
    ]
    p_trunc = ep.StripeTestProvider(api_key=FAKE_TEST_KEY, http_client=FakeHttpClient(get_responses=pages))
    with pytest.raises(AmbiguousRemoteOutcome):
        p_trunc.find_order_by_correlation(proposal_hash="prop_missing", amount_paise=75000, execution_id="exec_missing")

    # Any lookup error (including HTTP 429 rate limit or timeout) must raise AmbiguousRemoteOutcome,
    # never DefiniteRemoteFailure.
    for bad in (
        FakeResponse(429, {"error": {"code": "rate_limit", "message": "too many requests"}}),
        FakeResponse(503, {"error": {"message": "service unavailable"}}),
        requests.Timeout("lookup timed out"),
    ):
        p_err = ep.StripeTestProvider(api_key=FAKE_TEST_KEY, http_client=FakeHttpClient(get_responses=[bad]))
        with pytest.raises(AmbiguousRemoteOutcome):
            p_err.find_order_by_correlation(proposal_hash="prop_t", amount_paise=75000, execution_id="exec_t")


@pytest.mark.parametrize("bad_key", [FAKE_LIVE_KEY, FAKE_RK_LIVE_KEY, FAKE_PK_TEST_KEY, "", "sk_test_xxxxxxxx"])
def test_live_and_invalid_stripe_keys_are_refused_without_leaking_key(bad_key):
    with pytest.raises(StripeConfigurationError) as exc:
        validate_stripe_test_key(bad_key)
    msg = str(exc.value)
    if bad_key:
        assert bad_key not in msg
        # Ensure neither the suffix nor any secret fragment leaks into the error text.
        assert bad_key[-6:] not in msg


def test_provider_selection_defaults_to_razorpay_and_refuses_live_key_at_config_load(monkeypatch):
    monkeypatch.delenv("PAYMENT_PROVIDER", raising=False)
    monkeypatch.delenv("STRIPE_SECRET_KEY", raising=False)
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_test_dummy")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", "dummy_secret")

    assert cfg_mod.configured_payment_provider() == "razorpay"
    assert ep.provider_name() == ep.SIMULATED

    # Selecting stripe with placeholder/no key degrades to simulated
    monkeypatch.setenv("PAYMENT_PROVIDER", "stripe")
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_xxxxxxxx")
    cfg_sim = cfg_mod.refresh()
    assert cfg_sim.payment_provider == "stripe"
    assert "STRIPE_SECRET_KEY" in cfg_sim.payment_missing_required
    assert ep.provider_name() == ep.SIMULATED

    # Selecting stripe with valid sk_test_ key returns StripeTestProvider
    monkeypatch.setenv("STRIPE_SECRET_KEY", FAKE_TEST_KEY)
    cfg_ok = cfg_mod.refresh()
    assert cfg_ok.payment_provider == "stripe"
    assert "STRIPE_SECRET_KEY" not in cfg_ok.payment_missing_required
    assert isinstance(ep.get_provider(), ep.StripeTestProvider)
    assert ep.provider_name() == ep.STRIPE_TEST
    assert "Stripe test mode" in ep.mode_description()

    # Live Stripe key is refused at startup (config load) and never echoed in the error
    monkeypatch.setenv("STRIPE_SECRET_KEY", FAKE_LIVE_KEY)
    with pytest.raises(StripeConfigurationError) as exc:
        cfg_mod.refresh()
    assert FAKE_LIVE_KEY not in str(exc.value)
    assert FAKE_LIVE_KEY[-6:] not in str(exc.value)

    # Unknown PAYMENT_PROVIDER fails closed
    monkeypatch.setenv("PAYMENT_PROVIDER", "paypal")
    with pytest.raises(ValueError):
        cfg_mod.refresh()

    # Restore clean config state for subsequent tests
    monkeypatch.delenv("PAYMENT_PROVIDER", raising=False)
    monkeypatch.delenv("STRIPE_SECRET_KEY", raising=False)
    cfg_mod.refresh()


def test_stripe_absence_soon_after_the_attempt_is_not_treated_as_failure(monkeypatch):
    """StripeTestProvider must observe the same 120s quiet period as Razorpay in reconcile()."""
    from fastapi.testclient import TestClient

    from apps.api import execution as ex

    http = FakeHttpClient(get_responses=[FakeResponse(200, {"data": [], "has_more": False})])
    stripe_provider = ep.StripeTestProvider(api_key=FAKE_TEST_KEY, http_client=http)
    monkeypatch.setattr(ep, "get_provider", lambda: stripe_provider)

    from apps.api.main import app

    client = TestClient(app)
    now = int(time.time())
    row, _ = ex.open_execution(
        mission_id="MSN-STRIPE-QUIET-1",
        proposal_hash="s" * 64,
        approve_seq=920001,
        quote_id="q-stripe-quiet",
        amount_paise=149900,
        currency="INR",
        idempotency_key="idem-stripe-quiet-1",
        provider=ep.STRIPE_TEST,
        now_ts=now,
    )
    eid = row["execution_id"]
    ex.transition(eid, ex.EXECUTION_PENDING, now_ts=now)
    ex.transition(eid, ex.REMOTE_ATTEMPTED, now_ts=now)
    ex.transition(eid, ex.RECONCILIATION_REQUIRED, now_ts=now, last_error="response lost")

    r = client.post(f"/executions/{eid}/reconcile", headers={"X-API-Key": "test_app_api_key"})

    assert r.status_code == 202, r.text
    err = r.json()["detail"]["error"]
    assert err["error_code"] == "ABSENCE_NOT_YET_CONCLUSIVE"
    assert err["retryable"] is True
    assert err["retry_after_seconds"] > 0
    assert ex.get(eid)["state"] == ex.RECONCILIATION_REQUIRED


def test_stripe_truncated_list_keeps_execution_open_in_reconcile(monkeypatch):
    """If Stripe's list hits _RECONCILE_MAX_PAGES with has_more=True, reconcile() keeps execution open."""
    from fastapi.testclient import TestClient

    from apps.api import execution as ex

    pages = [
        FakeResponse(
            200,
            {"data": [_pi(f"pi_other_{i}", 1000, proposal_hash="other", execution_id=f"e_{i}")], "has_more": True},
        )
        for i in range(ep._RECONCILE_MAX_PAGES)
    ]
    stripe_provider = ep.StripeTestProvider(api_key=FAKE_TEST_KEY, http_client=FakeHttpClient(get_responses=pages))
    monkeypatch.setattr(ep, "get_provider", lambda: stripe_provider)

    from apps.api.main import app

    client = TestClient(app)
    old = int(time.time()) - ep.ABSENCE_QUIET_PERIOD_SECONDS - 60
    row, _ = ex.open_execution(
        mission_id="MSN-STRIPE-TRUNC-1",
        proposal_hash="t" * 64,
        approve_seq=920002,
        quote_id="q-stripe-trunc",
        amount_paise=149900,
        currency="INR",
        idempotency_key="idem-stripe-trunc-1",
        provider=ep.STRIPE_TEST,
        now_ts=old,
    )
    eid = row["execution_id"]
    ex.transition(eid, ex.EXECUTION_PENDING, now_ts=old)
    ex.transition(eid, ex.REMOTE_ATTEMPTED, now_ts=old)
    ex.transition(eid, ex.RECONCILIATION_REQUIRED, now_ts=old, last_error="response lost")

    r = client.post(f"/executions/{eid}/reconcile", headers={"X-API-Key": "test_app_api_key"})

    assert r.status_code == 503, r.text
    assert r.json()["detail"]["error"]["error_code"] == "RECONCILE_UNAVAILABLE"
    assert ex.get(eid)["state"] == ex.RECONCILIATION_REQUIRED
