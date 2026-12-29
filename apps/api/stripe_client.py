"""Stripe test-mode REST client using `requests` (zero extra HTTP dependencies).

Strictly enforces test-mode credentials (`sk_test_` prefix only) and never
includes any portion of an API key in error messages.
"""
from __future__ import annotations

import os
from typing import Any

import requests

from . import money
from .config import is_placeholder

BASE_URL = "https://api.stripe.com"
TIMEOUT_S = 30
_TEST_KEY_PREFIX = "sk_" + "test_"


class StripeConfigurationError(ValueError):
    """Raised when Stripe configuration is missing, invalid, or uses a live key."""


class StripeAPIError(Exception):
    def __init__(self, status_code: int, error: Any):
        self.status_code = status_code
        self.error = error
        code = ""
        message = ""
        if isinstance(error, dict):
            code = str(error.get("code") or error.get("type") or "")
            message = str(error.get("message") or "")
        self.code = code
        super().__init__(f"HTTP {status_code} {code} {message}".strip())


def validate_stripe_test_key(key: str | None) -> str:
    """Validate that `key` is a non-placeholder Stripe test-mode secret key.

    Accepts ONLY keys with the test-mode secret prefix (`sk_test_`).
    Refuses live keys, publishable/restricted keys, empty strings, and
    placeholders. Never includes any part of the key in the error message.
    """
    cleaned = (key or "").strip()
    if not cleaned or is_placeholder(cleaned):
        raise StripeConfigurationError(
            "STRIPE_SECRET_KEY is missing or is a placeholder; "
            "a Stripe test-mode secret key is required."
        )
    if not cleaned.startswith(_TEST_KEY_PREFIX) or len(cleaned) <= len(_TEST_KEY_PREFIX):
        raise StripeConfigurationError(
            "STRIPE_SECRET_KEY must be a Stripe test-mode secret key; "
            "live or unrecognized keys are refused."
        )
    return cleaned


def _resolve_key(api_key: str | None = None) -> str:
    raw = api_key if api_key is not None else os.environ.get("STRIPE_SECRET_KEY", "")
    return validate_stripe_test_key(raw)


def _validate_amount(amount_paise: int) -> None:
    """G4: money is positive int minor units, never float or bool."""
    if not isinstance(amount_paise, int) or isinstance(amount_paise, bool) or amount_paise <= 0:
        raise ValueError("G4: money is positive int minor units")


def _parse_json(resp: Any) -> dict[str, Any]:
    data = resp.json()
    if not isinstance(data, dict):
        raise ValueError("Stripe returned a non-object JSON payload")
    return data


def create_payment_intent(
    *,
    amount_paise: int,
    receipt: str,
    metadata: dict[str, Any],
    idempotency_key: str,
    currency: str = "inr",
    api_key: str | None = None,
    http_client: Any = None,
) -> dict[str, Any]:
    """POST /v1/payment_intents — create a test-mode PaymentIntent on api.stripe.com."""
    key = _resolve_key(api_key)
    _validate_amount(amount_paise)
    money.record(
        "create_order",
        amount_paise=amount_paise,
        receipt=receipt,
        idempotency_key=idempotency_key,
        provider="stripe_test",
    )

    clean_meta = {
        str(k): str(v)
        for k, v in metadata.items()
        if not str(k).startswith("_") and v is not None
    }
    clean_meta.setdefault("receipt", str(receipt))
    if idempotency_key:
        clean_meta.setdefault("idempotency_key", idempotency_key)

    form_data: dict[str, Any] = {
        "amount": amount_paise,
        "currency": currency.lower(),
    }
    for k, v in clean_meta.items():
        form_data[f"metadata[{k}]"] = v

    headers = {
        "Authorization": f"Bearer {key}",
    }
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key

    client = http_client or requests
    resp = client.post(
        f"{BASE_URL}/v1/payment_intents",
        data=form_data,
        headers=headers,
        timeout=TIMEOUT_S,
    )
    data = _parse_json(resp)
    if resp.status_code >= 400:
        raise StripeAPIError(resp.status_code, data.get("error", data))
    return data


def fetch_payment_intent(
    payment_intent_id: str,
    *,
    api_key: str | None = None,
    http_client: Any = None,
) -> dict[str, Any]:
    """GET /v1/payment_intents/{id} — fetch a single test-mode PaymentIntent."""
    key = _resolve_key(api_key)
    pi_id = (payment_intent_id or "").strip()
    if not pi_id:
        raise ValueError("payment_intent_id is required")

    client = http_client or requests
    resp = client.get(
        f"{BASE_URL}/v1/payment_intents/{pi_id}",
        headers={"Authorization": f"Bearer {key}"},
        timeout=TIMEOUT_S,
    )
    data = _parse_json(resp)
    if resp.status_code >= 400:
        raise StripeAPIError(resp.status_code, data.get("error", data))
    return data


def list_payment_intents(
    *,
    limit: int = 100,
    starting_after: str | None = None,
    created_gte: int | None = None,
    api_key: str | None = None,
    http_client: Any = None,
) -> dict[str, Any]:
    """GET /v1/payment_intents — list recent PaymentIntents for reconciliation."""
    key = _resolve_key(api_key)
    params: dict[str, Any] = {"limit": limit}
    if starting_after:
        params["starting_after"] = starting_after
    if created_gte is not None:
        params["created[gte]"] = int(created_gte)

    client = http_client or requests
    resp = client.get(
        f"{BASE_URL}/v1/payment_intents",
        params=params,
        headers={"Authorization": f"Bearer {key}"},
        timeout=TIMEOUT_S,
    )
    data = _parse_json(resp)
    if resp.status_code >= 400:
        raise StripeAPIError(resp.status_code, data.get("error", data))
    return data
