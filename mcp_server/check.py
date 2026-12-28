"""Shop a live store the way an AI agent does, and stop before checkout.

    sellable-mcp check www.allbirds.com --country US

Reads the store's UCP profile, searches its catalog, puts single items in a
throwaway cart and compares what search promised with what the cart says. No
checkout is created and no buyer details are sent.
"""
from __future__ import annotations

import ipaddress
import json
import math
import re
import socket
import time
from contextvars import ContextVar
from html import unescape
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

# UCP stores fetch this URL to learn what the calling agent supports. Shopify hosts it for testing.
AGENT = "https://shopify.dev/ucp/agent-profiles/examples/2026-08-25/valid-with-capabilities.json"
# The same tools over UCP's REST transport, which is what WooCommerce offers.
REST = {"search_catalog": "/catalog/search", "create_cart": "/carts", "cancel_cart": "/carts/{id}/cancel"}
SAMPLES = 3
REUSE_S = 60
_recent: dict[tuple[str, str], tuple[float, dict | str]] = {}
MAX_BYTES = 5_000_000
MAX_RETRY_AFTER_S = 10
_wait_on_429: ContextVar[bool] = ContextVar("wait_on_429", default=True)
MINOR_DIGITS = {
    # ISO 4217 currencies with zero minor units.
    **dict.fromkeys(
        ("BIF", "CLP", "DJF", "GNF", "ISK", "JPY", "KMF", "KRW", "PYG", "RWF", "UGX", "UYI", "VND", "VUV", "XAF", "XOF", "XPF"),
        0,
    ),
    # ISO 4217 currencies with three minor units.
    **dict.fromkeys(("BHD", "IQD", "JOD", "KWD", "LYD", "OMR", "TND"), 3),
}


HOST = re.compile(r"^[a-z0-9.-]+\.[a-z]{2,}", re.I)


class CannotCheck(Exception):
    """The walk could not run, so it says nothing about the store."""


class Broken(CannotCheck):
    """An address the store itself published is missing or crashes, so an agent would fail there too."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _text(value) -> str:
    """Store text is untrusted: one printable line, so it cannot drive a terminal or a CI log."""
    line = "".join(c if c.isprintable() else " " for c in unescape(str(value)))
    return " ".join(line.split())[:160]


def _money(amount, currency) -> str:
    digits = MINOR_DIGITS.get(currency, 2)
    return f"{amount / 10 ** digits:.{digits}f} {_text(currency)}"


def _retry_after_seconds(headers) -> float | None:
    raw = headers.get("Retry-After") if headers else None
    if raw is None:
        return None
    try:
        seconds = float(str(raw).strip())
    except ValueError:
        return None
    if not math.isfinite(seconds) or seconds < 0 or seconds > MAX_RETRY_AFTER_S:
        return None
    return seconds


def _said(body: dict) -> str:
    """The explanation inside a UCP, JSON-RPC or WordPress error, if there is one."""
    error = body.get("error") or body
    said = [m.get("content") for m in error.get("messages") or []]
    said += [(error.get("data") or {}).get("content"), error.get("content"), error.get("message")]
    return _text(re.sub(r"<[^<>]*>", " ", next((str(s) for s in said if s), "")[:2000]))


def _fetch(url: str, payload: dict | None = None) -> dict:
    if urlsplit(url).scheme != "https":
        raise CannotCheck(f"{_text(url)} is not an https address")
    headers = {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "sellable-check",
               "UCP-Agent": f'profile="{AGENT}"'}
    if payload is not None:
        headers["Idempotency-Key"] = str(uuid4())
    req = Request(url, None if payload is None else json.dumps(payload).encode(), headers)
    for attempt in range(2):
        try:
            with build_opener(_NoRedirect).open(req, timeout=20) as response:
                body = json.loads(response.read(MAX_BYTES))
            break
        except HTTPError as exc:
            if exc.code in (301, 302, 307, 308):
                raise CannotCheck(f"{_text(url)} redirects to {_text(exc.headers.get('Location'))}. "
                                  "Agents must not follow that, so check the final host") from exc
            if exc.code == 429:
                delay = _retry_after_seconds(exc.headers) if attempt == 0 and _wait_on_429.get() else None
                if delay is not None:
                    time.sleep(delay)
                    continue
                raise CannotCheck(f"{urlsplit(url).netloc} is turning away requests for now (HTTP 429). "
                                  "Try again in a few minutes") from exc
            try:
                said = _said(json.loads(exc.read(MAX_BYTES)))
            except (OSError, ValueError, RecursionError, AttributeError, TypeError):
                said = ""
            raise (Broken if exc.code in (404, 500) else CannotCheck)(
                f"{_text(url)} answered HTTP {exc.code}{said and ': '}{said}") from exc
        except (URLError, OSError) as exc:
            raise CannotCheck(f"no answer from {_text(url)}: {_text(getattr(exc, 'reason', exc))}") from exc
        except (ValueError, RecursionError) as exc:
            raise CannotCheck(f"{_text(url)} did not return JSON") from exc
    if not isinstance(body, dict):
        raise CannotCheck(f"{_text(url)} returned unexpected JSON")
    return body


def _call(service: dict, tool: str, **arguments) -> dict:
    endpoint = service["endpoint"]
    if service["transport"] == "rest":
        path = REST[tool].format(id=quote(arguments.pop("id", ""), safe=""))
        return _fetch(endpoint.rstrip("/") + path, next(iter(arguments.values()), {}))
    arguments["meta"] = {"ucp-agent": {"profile": AGENT}, "idempotency-key": str(uuid4())}
    body = _fetch(endpoint, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                             "params": {"name": tool, "arguments": arguments}})
    if "error" in body:
        raise CannotCheck(f"{tool} failed: {_said(body)}")
    return body["result"]["structuredContent"]


def _add_to_cart(service: dict, variant_id: str, context: dict) -> tuple[dict, dict | None]:
    """The cart, and the line for this variant if the store accepted it."""
    cart = _call(service, "create_cart", cart={
        "line_items": [{"quantity": 1, "item": {"id": variant_id}}], "context": context})
    cart = cart.get("cart", cart)  # Salla wraps the cart once more than the spec does
    if cart.get("id"):
        try:
            _call(service, "cancel_cart", id=cart["id"])
        except (CannotCheck, KeyError, TypeError):
            pass  # an empty session cart expires by itself
    line = next((x for x in cart.get("line_items") or [] if x["item"]["id"] == variant_id), None)
    return cart, line


def _reason(cart: dict) -> str:
    said = "; ".join(_text(m.get("content")) for m in cart.get("messages") or [])
    return f"The store said: {said}" if said else "The store gave no reason"


def _require_public(url: str) -> None:
    """Refuse hosts that are not plain public names, so the website cannot be aimed at a private network.

    The name could resolve differently a moment later. That still cannot reach a private service,
    because the request goes out only after its certificate matches the name.
    """
    host = urlsplit(url).netloc
    try:
        found = {info[4][0] for info in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
        public = bool(HOST.fullmatch(host)) and all(ipaddress.ip_address(a).is_global for a in found)
    except (OSError, ValueError) as exc:
        raise CannotCheck(f"{_text(host)} was not found") from exc
    if not public:
        raise CannotCheck(f"{_text(host)} is not a public store address")


def check_public(payload) -> dict:
    """`check` for the website, where a stranger names the store: public hosts only, and one walk per
    store and country a minute, failed ones included, so the site cannot be used to flood a store."""
    if (not isinstance(payload, dict) or set(payload) != {"store", "country"}
            or not all(isinstance(v, str) for v in payload.values())):
        raise ValueError("Send a store and a country.")
    key = (_host(payload["store"]), payload["country"])
    for old in [k for k, (at, _) in list(_recent.items()) if time.monotonic() - at > REUSE_S]:
        _recent.pop(old, None)
    outcome = _recent.get(key, (0, None))[1]
    if outcome is None:
        try:
            outcome = check(*key, public=True)
        except CannotCheck as exc:
            outcome = str(exc)
        _recent[key] = (time.monotonic(), outcome)
    if isinstance(outcome, str):
        raise CannotCheck(outcome)
    return outcome


def _host(store: str) -> str:
    store = store.strip()
    if not store:
        raise CannotCheck("store address is required, for example www.allbirds.com")
    # urlsplit silently removes tabs and newlines, so check before parsing.
    if any(c.isspace() for c in store):
        raise CannotCheck("The store address contains a space. Remove it and try again.")
    address = urlsplit(store if "//" in store else f"https://{store}")
    if address.username is not None or address.password is not None or "@" in address.netloc:
        raise CannotCheck("The store address must not contain a user name or password")
    if address.scheme not in ("", "http", "https"):
        raise CannotCheck(f"{_text(store)} is not a web address. Only http and https are supported")
    # Keep non-default ports visible to HOST for rejection.
    default_port = ":80" if address.scheme == "http" else ":443"
    host = address.netloc.lower().removesuffix(default_port)
    if not HOST.fullmatch(host):
        raise CannotCheck(f"{_text(store)} is not a store address")
    return host


def check(store: str, country: str = "US", query: str = "", public: bool = False) -> dict:
    """Walk one store. Raises CannotCheck when there is nothing to judge."""
    if not re.fullmatch(r"[A-Z]{2}", country):
        raise CannotCheck("country must be a two-letter code such as US")
    host = _host(store)
    token = _wait_on_429.set(not public)
    try:
        return _walk(host, country, query, public)
    except (KeyError, TypeError, AttributeError, IndexError, StopIteration, OverflowError) as exc:
        raise CannotCheck(f"{host} sent a response that does not match UCP ({type(exc).__name__}: {_text(exc)})") from exc
    finally:
        _wait_on_429.reset(token)


def _walk(host: str, country: str, query: str, public: bool) -> dict:
    checks: list[dict] = []

    def note(name, status, detail):
        checks.append({"name": name, "status": status, "detail": detail})

    def done():
        return {"store": host, "country": country, "ok": all(c["status"] != "fail" for c in checks), "checks": checks}

    if public:
        _require_public(f"https://{host}")
    ucp = _fetch(f"https://{host}/.well-known/ucp")["ucp"]
    services = ucp["services"].get("dev.ucp.shopping") or []
    service = next((s for kind in ("mcp", "rest") for s in services if s["transport"] == kind), None)
    if service is None:
        offered = ", ".join(_text(s["transport"]) for s in services) or "none"
        raise CannotCheck(f"{host} has no MCP or REST shopping endpoint (offers: {offered})")
    offers = ucp.get("capabilities") or {}
    missing = [what for name, what in (("catalog.search", "product search"), ("cart", "a cart"))
               if offers and f"dev.ucp.shopping.{name}" not in offers]
    if missing:
        raise CannotCheck(f"{host} does not offer agents {' or '.join(missing)}, so there is nothing to compare")
    if public:
        _require_public(service["endpoint"])
    note("profile", "ok", f"UCP {_text(ucp['version'])}, agents can connect")

    context = {"address_country": country}
    # UCP refuses a search that names nothing, so browsing is a filter every product passes.
    wanted = {"query": query} if query else {"filters": {"price": {"min": 0}}}
    try:
        found = _call(service, "search_catalog",
                      catalog={**wanted, "pagination": {"limit": 10}, "context": context})
    except Broken as exc:
        note("search", "fail", f"The store sends agents to an address that does not work: {exc}")
        return done()
    if "products" not in found:
        raise CannotCheck(f"search failed. {_reason(found)}")
    products = found["products"]
    if not products:
        hint = "" if public else "; pass --query with something the store sells"
        raise CannotCheck(f"search for {_text(query)!r} found nothing{hint}")
    variants = [(p, v) for p in products for v in p["variants"]]
    n_products, n_variants = len(products), len(variants)
    note(
        "search",
        "ok",
        f"{n_products} product{'s' * (n_products != 1)}, "
        f"{n_variants} variant{'s' * (n_variants != 1)} with a price and stock state",
    )

    # One variant per product, so a single odd product cannot decide the result.
    for_sale = list({p["id"]: (p, v) for p, v in reversed(variants) if v["availability"]["available"]}.values())[::-1]
    if not for_sale:
        note("cart", "skip", "Search listed nothing in stock")
    for product, variant in for_sale[:SAMPLES]:
        amount, currency = variant["price"]["amount"], variant["price"]["currency"]
        quoted = f"{_text(product['title'])}: search says in stock at {_money(amount, currency)}"
        try:
            cart, line = _add_to_cart(service, variant["id"], context)
        except Broken as exc:
            note("cart", "fail", f"{quoted}, the cart does not work: {exc}")
            return done()
        if line is None:
            note("cart", "fail", f"{quoted}, the cart refused it. {_reason(cart)}")
            continue
        paid = {t["type"]: t["amount"] for t in line["totals"]}
        subtotal = paid["subtotal"]
        tax = sum(t["amount"] for t in cart.get("totals") or [] if t["type"] == "tax")
        same_currency = cart["currency"] == currency
        if same_currency and amount in (subtotal, paid.get("total")):  # search may show the discounted price
            note("cart", "ok", f"{_text(product['title'])}: {_money(amount, currency)} in search and in the cart")
        elif same_currency and tax and abs(subtotal + tax - amount) <= 1:  # each part is rounded on its own
            note("cart", "ok", f"{_text(product['title'])}: {_money(amount, currency)} in search and in the cart, "
                               "where tax is listed separately")
        else:
            note("cart", "fail", f"{quoted}, the cart charges {_money(subtotal, cart['currency'])}")

    sold_out = next(((p, v) for p, v in variants if not v["availability"]["available"]), None)
    if sold_out is None:
        note("sold-out", "skip", "Search listed nothing sold out")
    else:
        product, variant = sold_out
        name = f"{_text(product['title'])} ({_text(variant['title'])})"
        try:
            _, line = _add_to_cart(service, variant["id"], context)
        except Broken as exc:
            note("sold-out", "fail", f"{name}: search says sold out, the cart does not work: {exc}")
            return done()
        if line is None:
            note("sold-out", "ok", f"{name}: the cart refuses it, as search says")
        else:
            note("sold-out", "fail", f"{name}: search says sold out, the cart accepted it")

    return done()


def _summary(result: dict) -> str:
    failed = sum(c["status"] == "fail" for c in result["checks"])
    return (f"{failed} problem{'s' * (failed != 1)} an agent would hit before checkout." if failed
            else "No problems found up to the cart. Checkout, shipping and tax were not tested.")


def _code(value) -> str:
    """Store text is untrusted: a code span shows links, tags, mentions and formulas as plain characters."""
    text = _text(value)
    fence = "`" * (max(map(len, re.findall("`+", text)), default=0) + 1)
    return f"{fence} {text} {fence}".replace("|", "\\|")  # a cell ends at a bare pipe, even inside a code span


def report_markdown(result: dict) -> str:
    """The same result as a table, for a GitHub Actions run's summary page."""
    lines = [f"### {result['store']}, buyer in {result['country']}", "",
             "| Status | Check | Detail |", "| --- | --- | --- |"]
    lines += [f"| {'**FAIL**' if c['status'] == 'fail' else c['status']} | {c['name']} | {_code(c['detail'])} |"
              for c in result["checks"]]
    return "\n".join([*lines, "", _summary(result)])


def report(result: dict) -> str:
    lines = [f"{result['store']}, buyer in {result['country']}", ""]
    lines += [f"  {c['status'].upper() if c['status'] == 'fail' else c['status']:<5} {c['name']:<9} {c['detail']}"
              for c in result["checks"]]
    return "\n".join([*lines, "", _summary(result)])
