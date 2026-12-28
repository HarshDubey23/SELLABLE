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
from decimal import Decimal, InvalidOperation
from html import unescape
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlsplit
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


# ISO 3166-1 alpha-2 codes assigned to a country or territory. The package has no
# dependencies, so the list lives here. "UK" is only exceptionally reserved, not assigned.
COUNTRIES = frozenset(
    (
        "AD AE AF AG AI AL AM AO AQ AR "
        "AS AT AU AW AX AZ BA BB BD BE "
        "BF BG BH BI BJ BL BM BN BO BQ "
        "BR BS BT BV BW BY BZ CA CC CD "
        "CF CG CH CI CK CL CM CN CO CR "
        "CU CV CW CX CY CZ DE DJ DK DM "
        "DO DZ EC EE EG EH ER ES ET FI "
        "FJ FK FM FO FR GA GB GD GE GF "
        "GG GH GI GL GM GN GP GQ GR GS "
        "GT GU GW GY HK HM HN HR HT HU "
        "ID IE IL IM IN IO IQ IR IS IT "
        "JE JM JO JP KE KG KH KI KM KN "
        "KP KR KW KY KZ LA LB LC LI LK "
        "LR LS LT LU LV LY MA MC MD ME "
        "MF MG MH MK ML MM MN MO MP MQ "
        "MR MS MT MU MV MW MX MY MZ NA "
        "NC NE NF NG NI NL NO NP NR NU "
        "NZ OM PA PE PF PG PH PK PL PM "
        "PN PR PS PT PW PY QA RE RO RS "
        "RU RW SA SB SC SD SE SG SH SI "
        "SJ SK SL SM SN SO SR SS ST SV "
        "SX SY SZ TC TD TF TG TH TJ TK "
        "TL TM TN TO TR TT TV TW TZ UA "
        "UG UM US UY UZ VA VC VE VG VI "
        "VN VU WF WS YE YT ZA ZM ZW "
    ).split()
)
# "XK" is not an ISO code, but Shopify uses it for Kosovo, so stores accept it.
ACCEPTED_COUNTRIES = COUNTRIES | {"XK"}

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


def _same_host_https_url(url: object, host: str) -> bool:
    if not isinstance(url, str) or not url or any(c.isspace() for c in url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme != "https" or parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return False
    return parts.netloc.lower().removesuffix(":443") == host


def _fetch_page(url: str, host: str, public: bool = False) -> str:
    if not _same_host_https_url(url, host):
        raise CannotCheck(f"{_text(url)} is not an https address on {_text(host)}")
    if public:
        _require_public(url)
    req = Request(url, None, {"Accept": "text/html", "User-Agent": "sellable-check"})
    for attempt in range(2):
        try:
            with build_opener(_NoRedirect).open(req, timeout=20) as response:
                raw = response.read(MAX_BYTES + 1)
                if len(raw) > MAX_BYTES:
                    raise CannotCheck(f"{_text(url)} response is too large")
                charset = response.headers.get_content_charset() or "utf-8"
                try:
                    return raw.decode(charset, errors="replace")
                except LookupError as exc:
                    raise CannotCheck(f"{_text(url)} used unknown charset {_text(charset)}") from exc
        except HTTPError as exc:
            if exc.code in (301, 302, 307, 308):
                raise CannotCheck(f"{_text(url)} redirects to {_text(exc.headers.get('Location'))}") from exc
            if exc.code == 429:
                delay = _retry_after_seconds(exc.headers) if attempt == 0 and _wait_on_429.get() else None
                if delay is not None:
                    time.sleep(delay)
                    continue
                raise CannotCheck(f"{_text(host)} is turning away requests for now (HTTP 429)") from exc
            raise CannotCheck(f"{_text(url)} answered HTTP {exc.code}") from exc
        except (URLError, OSError, UnicodeEncodeError, ValueError) as exc:
            raise CannotCheck(f"no answer from {_text(url)}: {_text(getattr(exc, 'reason', exc))}") from exc
    raise CannotCheck(f"no answer from {_text(url)}")


class _JSONLDParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._in_ld_json = False
        self._parts: list[str] = []
        self.blocks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "script":
            return
        script_type = next((v or "" for k, v in attrs if k.lower() == "type"), "")
        media_type = script_type.split(";", 1)[0].strip().lower()
        if media_type == "application/ld+json":
            self._in_ld_json = True
            self._parts = []

    def handle_data(self, data: str) -> None:
        if self._in_ld_json:
            self._parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self._in_ld_json and tag.lower() == "script":
            self.blocks.append("".join(self._parts))
            self._in_ld_json = False
            self._parts = []


def _jsonld_products(html: str) -> list[dict]:
    parser = _JSONLDParser()
    try:
        parser.feed(html)
    except (AssertionError, ValueError):
        return []
    products: list[dict] = []

    def walk(node: object) -> None:
        if isinstance(node, list):
            for item in node:
                walk(item)
            return
        if not isinstance(node, dict):
            return
        node_type = node.get("@type")
        types = node_type if isinstance(node_type, list) else [node_type]
        if any(t == "Product" for t in types if isinstance(t, str)):
            products.append(node)
        if "@graph" in node:
            walk(node["@graph"])

    for block in parser.blocks:
        try:
            walk(json.loads(block))
        except (ValueError, RecursionError):
            continue
    return products


def _flatten_offers(raw_offers: object) -> list[dict]:
    if isinstance(raw_offers, list):
        out: list[dict] = []
        for item in raw_offers:
            out.extend(_flatten_offers(item))
        return out
    if isinstance(raw_offers, dict):
        if "offers" in raw_offers and isinstance(raw_offers["offers"], (list, dict)):
            return _flatten_offers(raw_offers["offers"])
        return [raw_offers]
    return []


def _offer_identifies_variant(offer: dict) -> bool:
    offer_sku = offer.get("sku")
    if isinstance(offer_sku, str) and offer_sku.strip():
        return True
    offer_url = offer.get("url") or offer.get("@id")
    if isinstance(offer_url, str):
        try:
            query = urlsplit(offer_url).query
        except ValueError:
            return True
        if parse_qs(query).get("variant"):
            return True
    return False


def _offer_matches_variant(offer: dict, variant: dict) -> bool:
    vid = variant.get("id")
    sku = variant.get("sku")
    vurl = variant.get("url")
    offer_sku = offer.get("sku")
    if isinstance(offer_sku, str):
        offer_sku = offer_sku.strip()
        if offer_sku and offer_sku in {v.strip() for v in (sku, vid) if isinstance(v, str) and v.strip()}:
            return True
    offer_url = offer.get("url") or offer.get("@id")
    if isinstance(offer_url, str):
        if isinstance(vurl, str) and offer_url == vurl:
            return True
        try:
            query = urlsplit(offer_url).query
        except ValueError:
            return False
        if vid is not None and str(vid) in parse_qs(query).get("variant", []):
            return True
    return False


def _select_offer(products: list[dict], variant: dict, product_variant_count: int = 1) -> dict | None:
    offers: list[dict] = []
    for product in products:
        offers.extend(_flatten_offers(product.get("offers")))
    if not offers:
        return None
    matched = [offer for offer in offers if _offer_matches_variant(offer, variant)]
    if len(matched) == 1:
        return matched[0]
    if len(matched) == 0 and len(offers) == 1:
        if product_variant_count > 1 or _offer_identifies_variant(offers[0]):
            return None
        return offers[0]
    return None


def _decimal_to_minor(raw_price: object, currency: str) -> int | None:
    if isinstance(raw_price, bool) or raw_price is None:
        return None
    text = str(raw_price).strip()
    if not text or len(text) > 32 or "e" in text.lower():
        return None
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    if not value.is_finite() or value < 0:
        return None
    digits = MINOR_DIGITS.get(currency, 2)
    scaled = value * (Decimal(10) ** digits)
    if scaled != scaled.to_integral_value():
        return None
    return int(scaled)


def _check_page(product: dict, variant: dict, host: str, public: bool) -> tuple[str, str]:
    title = _text(product["title"])
    amount, currency = variant["price"]["amount"], variant["price"]["currency"]
    page_url = variant.get("url") or product.get("url")
    if not isinstance(page_url, str) or not page_url.strip():
        return "skip", f"{title}: search gave no product page address"
    if not _same_host_https_url(page_url, host):
        return "skip", f"{title}: product page is not an https address on {_text(host)}"
    try:
        html = _fetch_page(page_url, host, public=public)
    except CannotCheck as exc:
        return "skip", f"{title}: product page could not be checked ({exc})"
    products = _jsonld_products(html)
    if not products:
        return "skip", f"{title}: product page has no JSON-LD product data"
    offer = _select_offer(products, variant, product_variant_count=len(product.get("variants") or []))
    if offer is None:
        return "skip", f"{title}: product page offer is missing or ambiguous"
    page_currency = offer.get("priceCurrency")
    if not isinstance(page_currency, str) or not page_currency.strip():
        return "skip", f"{title}: product page offer has no currency"
    page_currency = page_currency.strip().upper()
    if page_currency != currency:
        return "skip", f"{title}: product page uses {_text(page_currency)}, search uses {_text(currency)}"
    page_minor = _decimal_to_minor(offer.get("price"), currency)
    if page_minor is None:
        return "skip", f"{title}: product page offer has no usable price"
    if page_minor == amount:
        return "ok", f"{title}: {_money(amount, currency)} in search and on the product page"
    return "fail", f"{title}: search says {_money(amount, currency)}, product page shows {_money(page_minor, currency)}"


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
    if country == "UK":
        raise CannotCheck("UK is not an ISO country code; use GB for the United Kingdom")
    if country not in ACCEPTED_COUNTRIES:
        raise CannotCheck(f"{country} is not an ISO 3166-1 country code such as US")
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
        page_status, page_detail = _check_page(product, variant, host, public)
        note("page", page_status, page_detail)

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
