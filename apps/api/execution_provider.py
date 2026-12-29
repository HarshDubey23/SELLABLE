"""The money provider boundary: one interface, two honest implementations.

`LiveRazorpayProvider` talks to api.razorpay.com in test mode.
`SimulatedProvider` runs the identical state machine with no network.

The simulated provider exists so that a fresh clone with no credentials
can still exercise the full authorization -> execution -> reconciliation
path. It is never described as "live" anywhere: every response, audit
entry and UI surface carries `provider: "simulated"`, and the simulated
order ids are prefixed `order_sim_` so they can never be mistaken for a
Razorpay identifier.

The critical contract both implementations share is the *classification
of outcomes*:

    returns dict            -> definitively executed
    DefiniteRemoteFailure   -> definitively refused (4xx, validation)
    AmbiguousRemoteOutcome  -> unknown (timeout, connection reset, 5xx,
                               unparseable body). NEVER guess.

Timeouts and 5xx are ambiguous on purpose. A gateway that returns 502
may still have created the order; only an authoritative read can say.
"""
from __future__ import annotations

import os
import time
import uuid
from typing import Any, Protocol

import requests

from . import money
from .config import PLACEHOLDER_VALUES, is_placeholder  # noqa: F401  (re-export)
from .execution import AmbiguousRemoteOutcome, DefiniteRemoteFailure

LIVE_TEST = "razorpay_test"
SIMULATED = "simulated"

# Reconciliation reads a list endpoint, so it pages rather than assuming
# one page holds everything. An account busier than one page would
# otherwise hide a live order and make it look like a missing one.
_RECONCILE_PAGE_SIZE = 100
_RECONCILE_MAX_PAGES = 5

# THE BUG THIS CONSTANT EXISTS FOR
# --------------------------------
# We injected a lost response against the real Razorpay test API, let the
# execution land in RECONCILIATION_REQUIRED, and reconciled seventeen
# seconds later. `/v1/orders` did not list the order yet, so the reconciler
# concluded NO_REMOTE_ORDER and marked the execution FAILED. The order
# existed the whole time; it appeared in the same listing minutes later.
#
# A list endpoint is not read-your-writes consistent. "I did not see it"
# and "it is not there" are different statements, and only the second one
# justifies calling a payment failed. Absence within this window leaves
# the execution in RECONCILIATION_REQUIRED and asks the caller to come
# back — which is the same refusal-to-guess the ambiguous outcome itself
# gets. Enforced in execution_api.reconcile and asserted in
# tests/test_payment_state_and_reconciliation.py.
LIST_IS_NOT_READ_YOUR_WRITES = True
ABSENCE_QUIET_PERIOD_SECONDS = 120


def _is_real(value: str) -> bool:
    """A credential counts only when it is neither empty nor a placeholder."""
    return not is_placeholder(value)


def order_matches(order_notes: dict[str, Any], order_amount: int, *,
                  proposal_hash: str, amount_paise: int,
                  execution_id: str | None = None,
                  quote_id: str | None = None) -> bool:
    """Is this provider order the one a given execution created?

    Basket equality alone is not identity: two purchases of the same
    basket in one mission share a proposal hash and an amount, and
    matching on those let reconciliation adopt the FIRST purchase's order
    as proof that the SECOND, which was never sent, had been paid.

    So when the caller names the execution, an order counts only if it
    carries that execution_id in its notes. Orders written before notes
    carried an execution_id fall back to the quote they were created
    from, which is also unique per purchase. A caller that names neither
    gets the old proposal-hash-and-amount match.
    """
    if (order_notes.get("proposal_hash") != proposal_hash
            or int(order_amount) != int(amount_paise)):
        return False
    if execution_id is None:
        return True
    noted = order_notes.get("execution_id")
    if noted:
        return str(noted) == execution_id
    return quote_id is not None and order_notes.get("quote_id") == quote_id


def razorpay_credentials_present() -> bool:
    """True only when both Razorpay keys look like real credentials."""
    return (_is_real(os.environ.get("RAZORPAY_KEY_ID", ""))
            and _is_real(os.environ.get("RAZORPAY_KEY_SECRET", "")))


class MoneyProvider(Protocol):
    name: str

    def create_order(self, *, amount_paise: int, receipt: str,
                     notes: dict[str, Any],
                     idempotency_key: str) -> dict[str, Any]: ...

    def find_order_by_correlation(self, *, proposal_hash: str,
                                  amount_paise: int,
                                  execution_id: str | None = None,
                                  quote_id: str | None = None
                                  ) -> dict[str, Any] | None: ...


class LiveRazorpayProvider:
    """Real test-mode calls against api.razorpay.com.

    Fault injection here simulates *the client's view* of a call, never
    Razorpay itself. `remote_timeout` really dispatches the order to
    api.razorpay.com and then discards the response, which is exactly what
    a lost reply looks like from this side: the order exists at Razorpay,
    and only an authoritative read can discover that. That makes the
    recovery demo real rather than theatrical — reconciliation genuinely
    pages Razorpay's order list and genuinely finds the order it made.
    """

    name = LIVE_TEST

    def create_order(self, *, amount_paise: int, receipt: str,
                     notes: dict[str, Any],
                     idempotency_key: str) -> dict[str, Any]:
        from . import razorpay_client as rp

        fault = str(notes.get("_fault") or "").strip()
        # Underscore-prefixed keys are ours; they never leave the process.
        clean_notes = {k: v for k, v in notes.items() if not k.startswith("_")}

        if fault == "remote_lost":
            # The request never left the client. Nothing was dispatched, so
            # an authoritative read must find nothing and resolve to FAILED.
            raise AmbiguousRemoteOutcome(
                "simulated connection reset before the request was dispatched "
                "to api.razorpay.com", dispatched=False)
        if fault == "remote_reject":
            # Do not send a deliberately malformed request to a real API to
            # manufacture a 4xx; raise the same classification it would.
            raise DefiniteRemoteFailure(
                "BAD_REQUEST_ERROR",
                "simulated definitive provider rejection (no request sent)")

        try:
            created = rp.create_order(
                amount_paise=amount_paise, receipt=receipt, notes=clean_notes,
                idempotency_key=idempotency_key)
            if fault == "remote_timeout":
                # The order WAS created at Razorpay. Dropping the response
                # is the whole point: the caller must now be unable to tell
                # whether it exists, and must refuse to guess.
                raise AmbiguousRemoteOutcome(
                    "simulated loss of Razorpay's response after the order "
                    "request was dispatched; the order may exist at Razorpay")
            return created
        except rp.RazorpayAPIError as exc:
            # 4xx is Razorpay telling us it did NOT do the thing.
            # 5xx means the request may have been applied before it failed.
            if 400 <= exc.status_code < 500:
                code = ""
                if isinstance(exc.error, dict):
                    code = str(exc.error.get("code", "")) or ""
                raise DefiniteRemoteFailure(
                    code or f"HTTP_{exc.status_code}", str(exc)) from exc
            raise AmbiguousRemoteOutcome(
                f"razorpay returned HTTP {exc.status_code}; "
                f"order may or may not exist") from exc
        except (requests.Timeout, requests.ConnectionError) as exc:
            raise AmbiguousRemoteOutcome(
                f"{type(exc).__name__}: request may have reached Razorpay"
            ) from exc
        except ValueError as exc:
            # Unparseable body — we cannot tell what happened.
            raise AmbiguousRemoteOutcome(f"unparseable response: {exc}") from exc

    def find_order_by_correlation(self, *, proposal_hash: str,
                                  amount_paise: int,
                                  execution_id: str | None = None,
                                  quote_id: str | None = None
                                  ) -> dict[str, Any] | None:
        """Authoritative reconciliation read.

        Razorpay exposes no public "fetch by idempotency key" lookup, so
        we do not pretend one exists. We page recent orders and match on
        the correlation fields we wrote into `notes` at creation time.

        Paging matters: `/v1/orders` returns a bounded page, and an
        account with more recent orders than one page would otherwise
        hide the one we are looking for and make a live order look like a
        missing one. We walk a bounded number of pages and stop early.

        Absence is NOT proof of failure. See `LIST_IS_NOT_READ_YOUR_WRITES`
        below and the quiet period in execution_api.reconcile.
        """
        from . import razorpay_client as rp

        money.record("list_orders_for_reconciliation")
        for page in range(_RECONCILE_MAX_PAGES):
            skip = page * _RECONCILE_PAGE_SIZE
            data = rp._get(
                f"/v1/orders?count={_RECONCILE_PAGE_SIZE}&skip={skip}")
            items = data.get("items", [])
            for item in items:
                notes = item.get("notes") or {}
                if order_matches(notes, int(item.get("amount", -1)),
                                 proposal_hash=proposal_hash,
                                 amount_paise=amount_paise,
                                 execution_id=execution_id,
                                 quote_id=quote_id):
                    return item
            if len(items) < _RECONCILE_PAGE_SIZE:
                break  # last page
        return None


class SimulatedProvider:
    """No-network implementation with the same outcome classification.

    Deterministic fault injection is available for the failure demo. It
    is explicit and opt-in — `fault` is only ever set from a request that
    asked for it, and the resulting state transitions are the real ones.
    """

    name = SIMULATED

    def __init__(self) -> None:
        self._orders: dict[str, dict[str, Any]] = {}

    def create_order(self, *, amount_paise: int, receipt: str,
                     notes: dict[str, Any],
                     idempotency_key: str) -> dict[str, Any]:
        money.record("create_order", amount_paise=amount_paise,
                     receipt=receipt, idempotency_key=idempotency_key,
                     provider=SIMULATED)
        fault = (notes.get("_fault") or "").strip()

        if fault == "remote_timeout":
            # The order IS recorded locally in the simulator, exactly like
            # a real gateway that applied the write before the response was
            # lost. Reconciliation must therefore find it.
            # Materialise it and then lose the response. Reconciliation
            # MUST be able to find this order — that is the whole point of
            # the scenario, and discarding the return value is deliberate.
            self._materialise(amount_paise, receipt, notes)
            raise AmbiguousRemoteOutcome(
                "simulated network timeout after the request was dispatched")
        if fault == "remote_lost":
            # Request never reached the provider. Reconciliation must find
            # nothing and resolve to FAILED.
            raise AmbiguousRemoteOutcome(
                "simulated connection reset before the request was applied",
                dispatched=False)
        if fault == "remote_reject":
            raise DefiniteRemoteFailure(
                "BAD_REQUEST_ERROR", "simulated definitive provider rejection")

        return self._materialise(amount_paise, receipt, notes)

    def _materialise(self, amount_paise: int, receipt: str,
                     notes: dict[str, Any]) -> dict[str, Any]:
        order = {
            "id": "order_sim_" + uuid.uuid4().hex[:14],
            "entity": "order",
            "amount": amount_paise,
            "currency": "INR",
            "receipt": receipt,
            "status": "created",
            "notes": {k: v for k, v in notes.items() if not k.startswith("_")},
            "created_at": int(time.time()),
            "provider": SIMULATED,
        }
        self._orders[order["id"]] = order
        return order

    def find_order_by_correlation(self, *, proposal_hash: str,
                                  amount_paise: int,
                                  execution_id: str | None = None,
                                  quote_id: str | None = None
                                  ) -> dict[str, Any] | None:
        for order in self._orders.values():
            if order_matches(order["notes"], order["amount"],
                             proposal_hash=proposal_hash,
                             amount_paise=amount_paise,
                             execution_id=execution_id, quote_id=quote_id):
                return order
        return None


STRIPE_TEST = "stripe_test"

# Map Stripe PaymentIntent statuses to SELLABLE's order/webhook vocabulary
# (created, authorized, captured, refunded, failed). A newly created
# PaymentIntent starts in `requires_payment_method`, which corresponds to
# `created` in SELLABLE's orders table.
_STRIPE_STATUS_MAP: dict[str, str] = {
    "requires_payment_method": "created",
    "requires_confirmation": "created",
    "requires_action": "created",
    "processing": "created",
    "requires_capture": "authorized",
    "succeeded": "captured",
    "canceled": "failed",
}


def stripe_credentials_present() -> bool:
    """True when STRIPE_SECRET_KEY is configured and passes test-mode validation.

    Raises StripeConfigurationError immediately if a non-placeholder live or
    unrecognized Stripe key is configured so live keys are never silently
    downgraded or accepted.
    """
    from .stripe_client import validate_stripe_test_key

    raw = os.environ.get("STRIPE_SECRET_KEY", "")
    if not _is_real(raw):
        return False
    validate_stripe_test_key(raw)
    return True


class StripeTestProvider:
    """Stripe test-mode provider behind the `MoneyProvider` protocol.

    Creates PaymentIntents on api.stripe.com in test mode (`sk_test_` only)
    with correlation metadata (`proposal_hash`, `execution_id`, `quote_id`,
    `receipt`). `find_order_by_correlation` fails closed with
    `AmbiguousRemoteOutcome` if pagination is truncated or lookup fails so
    neither `reconcile()` nor pre-create correlation checks ever treat an
    incomplete read as proof of absence.
    """

    name = STRIPE_TEST

    def __init__(self, *, api_key: str | None = None,
                 http_client: Any = None) -> None:
        from .stripe_client import validate_stripe_test_key

        self._api_key = validate_stripe_test_key(api_key) if api_key is not None else None
        self._http_client = http_client

    @staticmethod
    def _normalize_pi(pi: dict[str, Any]) -> dict[str, Any]:
        meta = dict(pi.get("metadata") or {})
        raw_status = str(pi.get("status") or "").strip().lower()
        status = _STRIPE_STATUS_MAP.get(raw_status, "created")
        return {
            "id": pi["id"],
            "entity": "payment_intent",
            "amount": int(pi["amount"]),
            "currency": str(pi.get("currency") or "inr").upper(),
            "receipt": str(meta.get("receipt", "")),
            "status": status,
            "notes": meta,
            "created_at": int(pi.get("created") or time.time()),
            "provider": STRIPE_TEST,
        }

    def create_order(self, *, amount_paise: int, receipt: str,
                     notes: dict[str, Any],
                     idempotency_key: str) -> dict[str, Any]:
        from . import stripe_client as sc

        # Validate credentials upfront before any fault simulation or HTTP call.
        sc.validate_stripe_test_key(
            self._api_key if self._api_key is not None
            else os.environ.get("STRIPE_SECRET_KEY", "")
        )

        fault = str(notes.get("_fault") or "").strip()
        clean_notes = {k: v for k, v in notes.items() if not k.startswith("_")}

        if fault == "remote_lost":
            raise AmbiguousRemoteOutcome(
                "simulated connection reset before the request was dispatched "
                "to api.stripe.com", dispatched=False)
        if fault == "remote_reject":
            raise DefiniteRemoteFailure(
                "invalid_request_error",
                "simulated definitive provider rejection (no request sent)")

        try:
            created = sc.create_payment_intent(
                amount_paise=amount_paise,
                receipt=receipt,
                metadata=clean_notes,
                idempotency_key=idempotency_key,
                api_key=self._api_key,
                http_client=self._http_client,
            )
            if fault == "remote_timeout":
                raise AmbiguousRemoteOutcome(
                    "simulated loss of Stripe's response after the "
                    "PaymentIntent request was dispatched; the payment may "
                    "exist at Stripe"
                )
            return self._normalize_pi(created)
        except sc.StripeAPIError as exc:
            if 400 <= exc.status_code < 500 and exc.status_code not in (409, 429):
                raise DefiniteRemoteFailure(
                    exc.code or f"HTTP_{exc.status_code}", str(exc)) from exc
            raise AmbiguousRemoteOutcome(
                f"stripe returned HTTP {exc.status_code}; "
                "payment intent may or may not exist"
            ) from exc
        except (requests.Timeout, requests.ConnectionError) as exc:
            raise AmbiguousRemoteOutcome(
                f"{type(exc).__name__}: request may have reached Stripe"
            ) from exc
        except ValueError as exc:
            if isinstance(exc, sc.StripeConfigurationError):
                raise
            raise AmbiguousRemoteOutcome(
                f"unparseable Stripe response: {exc}"
            ) from exc

    def find_order_by_correlation(self, *, proposal_hash: str,
                                  amount_paise: int,
                                  execution_id: str | None = None,
                                  quote_id: str | None = None
                                  ) -> dict[str, Any] | None:
        """Authoritative reconciliation read over `/v1/payment_intents`.

        Raises `AmbiguousRemoteOutcome` if the list is truncated at
        `_RECONCILE_MAX_PAGES` or if Stripe returns any API/network/parse
        error — an incomplete or failed lookup is never evidence of absence.
        """
        from . import stripe_client as sc
        from .store import db as store

        created_gte: int | None = None
        if quote_id:
            qrow = store.query_one(
                "SELECT created_at FROM quotes WHERE quote_id = ?",
                (quote_id,),
            )
            if qrow is not None and qrow.get("created_at") is not None:
                created_gte = max(0, int(qrow["created_at"]) - 3600)

        money.record("list_orders_for_reconciliation", provider=STRIPE_TEST)
        starting_after: str | None = None
        exhaustive = False
        try:
            for _ in range(_RECONCILE_MAX_PAGES):
                data = sc.list_payment_intents(
                    limit=_RECONCILE_PAGE_SIZE,
                    starting_after=starting_after,
                    created_gte=created_gte,
                    api_key=self._api_key,
                    http_client=self._http_client,
                )
                items = data.get("data")
                if not isinstance(items, list):
                    raise ValueError("Stripe list response missing 'data' list")
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    meta = item.get("metadata") or {}
                    try:
                        item_amount = int(item.get("amount", -1))
                    except (TypeError, ValueError):
                        continue
                    if order_matches(
                        meta,
                        item_amount,
                        proposal_hash=proposal_hash,
                        amount_paise=amount_paise,
                        execution_id=execution_id,
                        quote_id=quote_id,
                    ):
                        return self._normalize_pi(item)
                has_more = bool(data.get("has_more"))
                if not has_more or not items:
                    exhaustive = True
                    break
                last_id = items[-1].get("id")
                if not last_id:
                    break
                starting_after = str(last_id)
        except sc.StripeAPIError as exc:
            raise AmbiguousRemoteOutcome(
                f"stripe returned HTTP {exc.status_code} during lookup; "
                "payment state is unclear"
            ) from exc
        except (requests.Timeout, requests.ConnectionError) as exc:
            raise AmbiguousRemoteOutcome(
                f"{type(exc).__name__}: unable to confirm payment state at Stripe"
            ) from exc
        except ValueError as exc:
            if isinstance(exc, sc.StripeConfigurationError):
                raise
            raise AmbiguousRemoteOutcome(
                f"unparseable Stripe lookup response: {exc}"
            ) from exc

        if not exhaustive:
            raise AmbiguousRemoteOutcome(
                "Stripe PaymentIntent lookup was truncated after max pages; "
                "payment state is unclear"
            )
        return None


_SIMULATED_SINGLETON = SimulatedProvider()


def get_provider() -> MoneyProvider:
    """Pick the provider from configuration and real credentials.

    Razorpay remains the default when PAYMENT_PROVIDER is unset. When
    PAYMENT_PROVIDER=stripe, a live Stripe key is refused fail-closed.
    """
    from .config import configured_payment_provider

    selected = configured_payment_provider()
    if selected == "stripe":
        if stripe_credentials_present():
            return StripeTestProvider()
        return _SIMULATED_SINGLETON
    if razorpay_credentials_present():
        return LiveRazorpayProvider()
    return _SIMULATED_SINGLETON


def provider_name() -> str:
    from .config import configured_payment_provider

    selected = configured_payment_provider()
    if selected == "stripe":
        return STRIPE_TEST if stripe_credentials_present() else SIMULATED
    return LIVE_TEST if razorpay_credentials_present() else SIMULATED


def mode_description() -> str:
    from .config import configured_payment_provider

    selected = configured_payment_provider()
    if selected == "stripe":
        if stripe_credentials_present():
            return "Stripe test mode — real PaymentIntents on api.stripe.com"
        return ("Simulated provider — no Stripe test credentials configured; "
                "no network calls, order ids prefixed order_sim_")
    if razorpay_credentials_present():
        return "Razorpay test mode — real orders on api.razorpay.com"
    return ("Simulated provider — no Razorpay credentials configured; "
            "no network calls, order ids prefixed order_sim_")
