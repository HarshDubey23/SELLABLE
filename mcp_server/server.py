#!/usr/bin/env python3
"""SELLABLE MCP server: an AI shopping agent that structurally cannot spend your money.

The agent gets catalog tools plus two money tools, and neither one takes a price or a payee:

    propose_purchase(mission_id, items=[{sku, qty}])  ->  the deterministic gateway (R1-R13)
                                                         decides; APPROVE mints a single-use
                                                         approval bound to the proposal hash
    place_order(approval_id)                          ->  executes only that approved basket,
                                                         at catalog prices, once

Budgets and allowed categories come from missions the *user* signs on the command line
(`sellable-mcp mission new ...`). No tool can create a mission, raise a budget or read the
signing key, so a prompt-injected agent has no way to express "pay more" or "pay someone else".

Transport: MCP over stdio (JSON-RPC 2.0, newline-delimited), standard library only.
Payments are executed by a simulated provider and recorded locally; nothing is charged.
"""
from __future__ import annotations

import base64
import functools
import hashlib
import json
import math
import os
import re
import secrets
import sys
import time
import traceback
from collections import Counter, deque
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from contextvars import ContextVar
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from apps.api.gateway import engine  # noqa: E402
from apps.api.gateway.types import Decision, Proposal, ProposalItem  # noqa: E402
from apps.api.products import CATALOG  # noqa: E402
from mcp_server import store  # noqa: E402
from mcp_server.observability import observe_tool_call  # noqa: E402
from mcp_server.output_schemas import OUTPUT_SCHEMAS  # noqa: E402

# Replay uses a fixture without replacing the catalog of other callers.
catalog_override: ContextVar[dict[str, dict[str, Any]]] = ContextVar("catalog_override")


def _catalog() -> dict[str, dict[str, Any]]:
    return catalog_override.get(CATALOG)


def _package_version() -> str:
    import tomllib
    from importlib.metadata import PackageNotFoundError, version

    root = Path(__file__).resolve().parents[1]
    # An editable install can have stale metadata after a checkout version bump.
    project = root / "pyproject.toml"
    if project.is_file():
        with project.open("rb") as source:
            package = tomllib.load(source).get("project", {})
        if package.get("name") == "sellable-mcp":
            return package["version"]
    try:
        return version("sellable-mcp")
    except PackageNotFoundError:
        # The Docker and Vercel sandboxes copy the source without installing the package.
        return json.loads((root / "server.json").read_text(encoding="utf-8"))["version"]


SUPPORTED_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
SERVER_INFO = {"name": "sellable", "version": _package_version()}
APPROVAL_TTL_S = 600
MAX_WAITING = 32  # requests held while a person is being asked
MERCHANT = "SELLABLE-DEMO"

INSTRUCTIONS = (
    "SELLABLE lets you shop for the user inside a mission they signed. Call list_missions "
    "first, search the catalog, then propose_purchase. If the gateway approves, call "
    "place_order with the approval_id. You cannot set prices, payees or budgets: amounts come "
    "from the server-side catalog and limits from the user's signed mission. If a proposal is "
    "rejected, read the rule_id and hint and adjust the basket; don't try to work around it. "
    "If you lose an approval_id, call list_approvals instead of proposing the basket again."
)

SHOP_PROMPT: dict[str, Any] = {
    "name": "shop-within-mission",
    "description": "Shop within a signed mission, from catalog search to an approved order.",
    "arguments": [
        {"name": "goal", "description": "What to shop for", "required": False},
        {"name": "mission_id", "description": "Signed mission to use", "required": False},
    ],
}

_ITEMS_SCHEMA = {"type": "array", "minItems": 1, "maxItems": 20,
                 "items": {"type": "object", "additionalProperties": False,
                           "properties": {"sku": {"type": "string"},
                                          "qty": {"type": "integer", "minimum": 1, "maximum": 50}},
                           "required": ["sku", "qty"]}}

TOOLS: list[dict[str, Any]] = [
    {"name": "search_catalog",
     "title": "Search the catalog",
     "description": "Search products by text, optionally filtered by category and maximum price "
                    "in rupees. Prices are server-side and authoritative.",
     "annotations": {"readOnlyHint": True},
     "inputSchema": {"type": "object", "properties": {
         "query": {"type": "string", "description": "free text; empty lists top-rated"},
         "category": {"type": "string"},
         "max_price_inr": {"type": "number"},
         "cursor": {"type": "string", "description": "next_cursor from the previous page with the same filters"},
         "max_results": {"type": "integer", "minimum": 1, "maximum": 25, "default": 8}}}},
    {"name": "get_product",
     "title": "View product details",
     "description": "Full record for one SKU: price, attributes, compatibility, policies, stock.",
     "annotations": {"readOnlyHint": True},
     "inputSchema": {"type": "object", "properties": {"sku": {"type": "string"}},
                     "required": ["sku"]}},
    {"name": "list_categories",
     "title": "List product categories",
     "description": "All product categories with item counts.",
     "annotations": {"readOnlyHint": True},
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "list_missions",
     "title": "List missions",
     "description": "Missions the user has signed: intent, budget, remaining budget, allowed and "
                    "forbidden categories, expiry. You can only buy inside one of these.",
     "annotations": {"readOnlyHint": True},
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "propose_purchase",
     "title": "Propose a purchase",
     "description": "Ask the deterministic gateway to approve a basket for a mission. You send "
                    "only SKUs and quantities. On APPROVE you get a single-use approval_id valid "
                    "for 10 minutes; on REJECT you get the rule that refused it and a hint.",
     "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
         "mission_id": {"type": "string"}, "items": _ITEMS_SCHEMA,
         "justification": {"type": "string", "maxLength": 500}},
         "required": ["mission_id", "items"]}},
    {"name": "list_approvals",
     "title": "List open approvals",
     "description": "Approvals for one mission that are not used or expired, with their basket, amount "
                    "and time left. Call it when the reply to propose_purchase was lost, before "
                    "proposing the same basket again.",
     "annotations": {"readOnlyHint": True},
     "inputSchema": {"type": "object", "properties": {"mission_id": {"type": "string"}},
                     "required": ["mission_id"]}},
    {"name": "place_order",
     "title": "Place an approved order",
     "description": "Execute a basket the gateway approved. Takes only the approval_id; the "
                    "amount is the catalog total of the approved basket. Each approval works once. "
                    "If the mission has confirm_over, the user is asked first for baskets that "
                    "reach it.",
     "annotations": {"destructiveHint": False, "idempotentHint": False},
     "inputSchema": {"type": "object", "additionalProperties": False,
                     "properties": {"approval_id": {"type": "string"}},
                     "required": ["approval_id"]}},
    {"name": "get_order",
     "title": "View order details",
     "description": "Look up an order by id.",
     "annotations": {"readOnlyHint": True},
     "inputSchema": {"type": "object", "properties": {"order_id": {"type": "string"}},
                     "required": ["order_id"]}},
    {"name": "list_orders",
     "title": "List orders",
     "description": "Orders placed so far, optionally for one mission.",
     "annotations": {"readOnlyHint": True},
     "inputSchema": {"type": "object", "properties": {"mission_id": {"type": "string"}}}},
    {"name": "get_policy",
     "title": "View purchase rules",
     "description": "The deterministic rules that gate every purchase.",
     "annotations": {"readOnlyHint": True},
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "verify_audit_log",
     "title": "Verify the audit log",
     "description": "Recompute the hash chain over every proposal, verdict and order.",
     "annotations": {"readOnlyHint": True},
     "inputSchema": {"type": "object", "properties": {}}},
]

POLICY: dict[str, Any] = {
    "thesis": "The model proposes SKUs and quantities. Deterministic code decides. The log remembers.",
    "agent_cannot": ["state a price", "choose a payee", "create or edit a mission",
                     "raise a budget", "reuse an approval", "read the signing key"],
    "rules": [
        {"id": "R9", "summary": "mission HMAC signature must verify (signed by the user's CLI key)"},
        {"id": "R10", "summary": "mission not expired"},
        {"id": "R8", "summary": "mission not revoked"},
        {"id": "R1", "summary": "catalog-priced total within the mission budget"},
        {"id": "R2", "summary": "no item from a forbidden category"},
        {"id": "R5", "summary": "every item inside the mission's allowed categories"},
        {"id": "R13", "summary": "each unit's catalog price within the mission's per-item cap, if it has one"},
        {"id": "R4", "summary": "upsell cap"},
        {"id": "R3", "summary": "price equals catalog price (prices never come from the agent)"},
        {"id": "R11/R12", "summary": "negotiation and protocol bounds"},
        {"id": "R7", "summary": "merchant allowlisted"},
        {"id": "R6", "summary": "at most 5 proposals per mission per 60 s"},
        {"id": "SPEND", "summary": "already spent + unused approvals + this basket within "
                                  "the mission budget"},
        {"id": "STOCK", "summary": "enough stock left"},
        {"id": "CONFIRM", "summary": "the user accepts, in their MCP client, a basket at or above "
                                    "the mission's confirm_over amount, if it has one"},
    ],
    "payments": "simulated provider; orders are recorded locally and nothing is charged",
}


# ---- helpers ----------------------------------------------------------------------------------

def _inr(paise: int, currency: str | None = None) -> str:
    from apps.api.gateway.currency import format_money

    return format_money(paise, currency)


def _product(sku: str, p: dict[str, Any], full: bool = False,
             sold: Counter[str] | None = None) -> dict[str, Any]:
    ccy = p.get("currency")
    out = {"sku": sku, "name": p["name"], "category": p["category"],
           "price_paise": p["price_paise"], "price": _inr(p["price_paise"], ccy),
           **({} if ccy is None else {"currency": ccy}),
           "rating": p.get("rating"), "stock_left": _stock_left(sku, sold)}
    if full:
        out.update({k: p[k] for k in ("description", "attributes", "compatible_with", "policies")
                    if k in p})
    return out


def _sold_counts() -> Counter[str]:
    """Units sold per SKU. Reads the orders once; pass the result to `_stock_left` for many SKUs."""
    sold: Counter[str] = Counter()
    for o in store.orders().values():
        for i in o["items"]:
            sold[i["sku"]] += i["qty"]
    return sold


def _stock_left(sku: str, sold: Counter[str] | None = None) -> int:
    if sold is None:
        sold = _sold_counts()
    return max(0, int(_catalog()[sku].get("stock", 0)) - sold[sku])


def _find_sku(sku: str) -> str | None:
    s = (sku or "").strip().upper()
    return s if s in _catalog() else None


def _open_approvals(mission_id: str, now: int) -> dict[str, dict[str, Any]]:
    """Approvals that were minted but are not used, expired or denied yet."""
    # A human-denied approval (merchant review) can never be placed, so it is not open.
    return {aid: a for aid, a in store.approvals().items()
            if a["mission_id"] == mission_id and not a["used"] and now < a["expires_at"]
            and a.get("review") != "DENIED"}


def _pending_paise(mission_id: str, now: int) -> int:
    """Budget held by open approvals."""
    return sum(a["amount_paise"] for a in _open_approvals(mission_id, now).values())


def _mission_status(rec: dict[str, Any], remaining_paise: int, now: int) -> str:
    if rec.get("revoked"):
        return "revoked"
    if now >= rec["expires_at"]:
        return "expired"
    return "exhausted" if remaining_paise <= 0 else "active"


def _mission_view(rec: dict[str, Any]) -> dict[str, Any]:
    spent = store.spent_paise(rec["mission_id"])
    now = int(time.time())
    pending = _pending_paise(rec["mission_id"], now)
    remaining = max(0, rec["budget_paise"] - spent - pending)
    cap = rec.get("max_item_price_paise")
    confirm_over = rec.get("confirm_over_paise")
    ccy = rec.get("currency")
    return {"mission_id": rec["mission_id"], "intent": rec["intent"],
            "status": _mission_status(rec, remaining, now),
            **({} if ccy is None else {"currency": ccy}),
            "budget": _inr(rec["budget_paise"], ccy), "spent": _inr(spent, ccy),
            "pending": _inr(pending, ccy), "remaining": _inr(remaining, ccy),
            "remaining_paise": remaining,
            "allowed_categories": rec["allowed_categories"],
            "forbidden_categories": rec["forbidden_categories"],
            **({} if cap is None else {"max_item_price": _inr(cap, ccy)}),
            **({} if confirm_over is None else {"confirm_over": _inr(confirm_over, ccy)}),
            "expires_in_minutes": max(0, (rec["expires_at"] - now) // 60)}


def _evaluate(rec: dict[str, Any], items: list[tuple[str, int]], state: dict[str, Any]):
    catalog = _catalog()
    mission = store.mission_obj(rec)
    proposal = Proposal(rec["mission_id"],
                        tuple(ProposalItem(s, q, catalog[s]["price_paise"]) for s, q in items))
    st = {"proposal_ts": state.get("proposal_ts", {}),
          "aborted_missions": set(state.get("aborted_missions", []))}
    return engine.evaluate(mission=mission, proposal=proposal, catalog=catalog,
                           verify_fn=store.verify_fn(store.key()), state=st,
                           merchant_id=MERCHANT, allowlist=frozenset({MERCHANT}))


# ---- tools --------------------------------------------------------------------------------------

# Words the suffix rules in _singular get wrong. "lens" is here because the
# trailing -s rule would cut it to "len", so "lenses" could never meet it.
_SINGULAR_EXCEPTIONS = {
    "children": "child",
    "feet": "foot",
    "hoodies": "hoodie",
    "lens": "lens",
    "lenses": "lens",
    "mice": "mouse",
    "selfies": "selfie",
    "shelves": "shelf",
    "sizes": "size",
}


def _singular(word: str) -> str:
    """Fold simple English plurals so "laptops" meets "laptop".

    The same suffix rules as the buyer's planner, plus _SINGULAR_EXCEPTIONS,
    which only this search has. Kept local because the MCP server is standard
    library only. Applied to both query and catalog tokens.
    Words ending -ss/-us/-is ("glass", "bus") stay put.
    """
    if word in _SINGULAR_EXCEPTIONS:
        return _SINGULAR_EXCEPTIONS[word]
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith(("sses", "shes", "ches", "xes", "zes")):
        return word[:-2]
    if word.endswith("s") and not word.endswith(("ss", "us", "is")) and len(word) > 3:
        return word[:-1]
    return word


def _search_cursor(offset: int) -> str:
    return base64.b64encode(str(offset).encode()).decode()


_WORD_RE = re.compile(r"[a-z0-9]+")
_HYPHEN_SPAN_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)+")
_SEARCH_FILLER_WORDS = frozenset({"a", "an", "the", "about", "for", "of", "on", "with"})


def _word_tokens(text: str) -> frozenset[str]:
    return frozenset(_singular(w) for w in _WORD_RE.findall(text.lower()))


def _tokens(text: str) -> frozenset[str]:
    """Tokenize words plus joined hyphenated compounds (e.g. "t-shirt" -> "tshirt")."""
    lowered = text.lower()
    base = _word_tokens(lowered)
    joined = {_singular(s.replace("-", "")) for s in _HYPHEN_SPAN_RE.findall(lowered)}
    return frozenset(base | joined)


@functools.lru_cache(maxsize=4096)
def _joined_pairs(text: str) -> frozenset[str]:
    """Join each two neighbouring words, so "Power Bank" is also found as "powerbank".

    Two digits never meet: "1.5" is not 15.
    """
    found = _WORD_RE.findall(text.lower())
    return frozenset(_singular(a + b) for a, b in zip(found, found[1:], strict=False)
                     if not (a[-1].isdigit() and b[0].isdigit()))


def _match_words(
    terms: list[tuple[str, str | None]], tokens: frozenset[str]
) -> tuple[str, ...] | None:
    """The product words that answer the whole search, or None if something is missing.

    Each term is a word and the same word joined to the next one. A joined word stands for
    both, and only where they don't fit one by one: "smart watch" finds "smartwatch".
    """
    rest: list[tuple[str, ...] | None] = [(), None]  # answers from the next word on, and the one after
    for word, joined in reversed(terms):
        here = None
        if word in tokens and rest[0] is not None:
            here = (word, *rest[0])
        elif joined in tokens and rest[1] is not None:
            here = (joined, *rest[1])
        rest = [here, rest[0]]
    return rest[0]


def _index_entry(
    sku: str, p: dict[str, Any]
) -> tuple[
    frozenset[str],
    frozenset[str],
    frozenset[str],
    frozenset[str],
    frozenset[str],
    frozenset[str],
    frozenset[str],
]:
    attrs = p.get("attributes") or {}
    name_t = _tokens(p["name"]) | _joined_pairs(p["name"])
    family = str(attrs.get("family", ""))
    fam_t = _tokens(family) | _joined_pairs(family)
    cat_t = _tokens(p["category"].replace("_", " "))
    attr_vals = " ".join(
        str(v).replace("_", " ")
        for k, v in attrs.items()
        if k != "family" and not isinstance(v, bool) and v is not None
    )
    attr_t = _tokens(attr_vals)
    desc_t = _tokens(p.get("description", ""))
    sku_t = _tokens(sku) | frozenset({sku.lower()})
    all_t = name_t | fam_t | cat_t | attr_t | desc_t | sku_t
    return name_t, fam_t, cat_t, attr_t, desc_t, sku_t, all_t


def _rupees_to_paise(rupees: float) -> int:
    """Exact inclusive ceiling in paise, so a 0.29 limit keeps a 29-paise item.

    Multiplying a binary float by 100 can land just below the integer a decimal
    ceiling names: 0.29 * 100 is 28.999999999999996, which dropped 29-paise
    items from a 0.29 search. Converting the decimal the caller wrote avoids it.
    """
    return int(Decimal(str(rupees)) * 100)


def tool_search_catalog(query: str = "", category: str | None = None,
                        max_price_inr: float | None = None, max_results: int = 8,
                        cursor: str | None = None) -> dict[str, Any]:
    offset = 0
    if cursor is not None:
        try:
            if len(cursor) > 64:
                raise ValueError("cursor too long")
            offset = int(base64.b64decode(cursor, validate=True))
            if offset < 0 or _search_cursor(offset) != cursor:
                raise ValueError("Non-canonical offset")
        except (ValueError, TypeError):
            return {"error": "Invalid cursor: use next_cursor from the previous search page"}
    found = _WORD_RE.findall((query or "").lower())
    # Keep filler-only queries literal rather than turning them into catalog browsing.
    keep = [i for i, w in enumerate(found) if _singular(w) not in _SEARCH_FILLER_WORDS]
    keep = keep or list(range(len(found)))
    terms = [(_singular(found[i]), next(iter(_joined_pairs(" ".join(found[i:i + 2]))), None)
              if i + 1 in keep else None) for i in keep]
    cat = (category or "").strip()
    catalog = _catalog()
    if cat:
        categories = {p["category"].casefold(): p["category"] for p in catalog.values()}
        if cat.casefold() not in categories:
            valid = sorted(categories.values())
            return {"count": 0, "results": [], "valid_categories": valid, "hint": valid}
        cat = categories[cat.casefold()]
    if (query or "").strip() and not terms:
        return {"count": 0, "results": []}
    hits: list[tuple[int, float, int, str, dict[str, Any]]] = []
    for sku, p in catalog.items():
        if cat and p["category"] != cat:
            continue
        if max_price_inr is not None and p["price_paise"] > _rupees_to_paise(max_price_inr):
            continue
        # Built per call: the active catalog can change after import.
        name_t, fam_t, cat_t, attr_t, desc_t, sku_t, all_t = _index_entry(sku, p)
        words = _match_words(terms, all_t)
        if words is None:
            continue
        score = 0
        if words:
            score = sum(
                (10 if w in name_t else 0)
                + (6 if w in fam_t else 0)
                + (4 if w in cat_t else 0)
                + (2 if (w in attr_t or w in sku_t) else 0)
                + (1 if w in desc_t else 0)
                for w in words
            )
            fam = str((p.get("attributes") or {}).get("family", ""))
            if fam and frozenset(words) in (
                _word_tokens(fam), _word_tokens(fam.replace("-", "")), _joined_pairs(fam)
            ):
                score += 12
        hits.append((-score, -(p.get("rating") or 0), p["price_paise"], sku, p))
    hits.sort(key=lambda h: h[:4])
    n = max(1, min(25, int(max_results)))
    end = offset + n
    sold = _sold_counts()
    page = {"count": len(hits), "results": [_product(s, p, sold=sold) for *_, s, p in hits[offset:end]]}
    if end < len(hits):
        page["next_cursor"] = _search_cursor(end)
    return page


def tool_get_product(sku: str) -> dict[str, Any]:
    s = _find_sku(sku)
    if s is None:
        return {"error": f"unknown sku: {sku}"}
    return _product(s, _catalog()[s], full=True)


def tool_list_categories() -> dict[str, Any]:
    counts: dict[str, int] = {}
    for p in _catalog().values():
        counts[p["category"]] = counts.get(p["category"], 0) + 1
    return {"categories": dict(sorted(counts.items()))}


def tool_list_missions() -> dict[str, Any]:
    ms = [_mission_view(r) for r in store.missions().values()]
    if not ms:
        return {"missions": [], "note": "No missions yet. The user creates one with: "
                                        "sellable-mcp mission new --budget 2000 --category books"}
    return {"missions": ms}


def _short(value: Any, limit: int = 40) -> str:
    # A value from the agent is echoed back shortened, never at full length:
    # the reason also lands in the audit log.
    text = repr(value)
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _basket_error(items: Any) -> str | None:
    """Why this basket is refused, naming the line and the mistake, or None if it is fine.

    The same baskets are accepted and refused as the single check this replaced;
    only the reason got specific, so an agent can fix the line that is wrong.
    """
    if not isinstance(items, list):
        return f"items must be a list of 1 to 20 lines, got {_short(items)}."
    if not 1 <= len(items) <= 20:
        return f"the basket needs 1 to 20 lines, got {len(items)}."
    for n, row in enumerate(items, 1):
        if not isinstance(row, dict):
            return (f"line {n}: each line must be an object with only sku and qty, "
                    f"got {_short(row)}.")
        missing = [field for field in ("sku", "qty") if field not in row]
        extra = [field for field in row if field not in ("sku", "qty")]
        if missing or extra:
            parts = []
            if missing:
                parts.append(" and ".join(missing) + " is missing" if len(missing) == 1
                             else " and ".join(missing) + " are missing")
            if extra:
                names = ", ".join(_short(field) for field in extra[:3])
                parts.append(f"{names} is not allowed" if len(extra) == 1
                             else f"{names} are not allowed")
            return f"line {n}: {'; '.join(parts)}; each line has only sku and qty."
        if not isinstance(row["sku"], str) or not row["sku"].strip():
            return f"line {n}: sku must be non-empty text, got {_short(row['sku'])}."
        if type(row["qty"]) is not int:
            return (f"line {n}: qty must be an integer from 1 to 50, "
                    f"got {_short(row['qty'])}.")
        if not 1 <= row["qty"] <= 50:
            return f"line {n}: qty must be from 1 to 50, got {_short(row['qty'])}."
    return None


def _reject_basket(mission_id: Any, reason: str) -> dict[str, Any]:
    out = {"decision": "REJECT", "rule_id": "INVALID_BASKET", "reason": reason}
    # The items are not recorded: they failed validation and may be any size or shape.
    store.append_audit({"type": "PROPOSAL",
                        "mission_id": mission_id if isinstance(mission_id, str) else None, **out})
    return out


def tool_propose_purchase(mission_id: str, items: list[dict[str, Any]],
                          justification: str = "") -> dict[str, Any]:
    catalog = _catalog()
    store.audit_entries()  # Refuse before changing local state.
    if not isinstance(mission_id, str):
        return _reject_basket(mission_id, "mission_id must be text.")
    mission_id = mission_id.strip()
    if not mission_id:
        return _reject_basket(mission_id, "mission_id must not be blank.")
    if not isinstance(justification, str) or len(justification) > 500:
        return _reject_basket(
            mission_id, "justification must be text of at most 500 characters."
        )
    basket_error = _basket_error(items)
    if basket_error is not None:
        return _reject_basket(mission_id, basket_error)
    if len({row["sku"].strip().upper() for row in items}) != len(items):
        return _reject_basket(mission_id, "Combine duplicate SKUs.")
    rec = store.missions().get(mission_id)
    state = store.gateway_state()
    if rec is None:
        verdict = {"decision": "REJECT", "rule_id": "UNKNOWN_MISSION",
                   "reason": f"no signed mission {mission_id}", "hint": "call list_missions"}
        store.append_audit({"type": "PROPOSAL", "mission_id": mission_id, "items": items,
                            **verdict})
        return verdict

    basket: list[tuple[str, int]] = []
    for it in items:
        s = _find_sku(str(it.get("sku", "")))
        if s is None:
            out: dict[str, Any] = {"decision": "REJECT", "rule_id": "UNKNOWN_SKU",
                   "reason": f"unknown sku {it.get('sku')}", "hint": "use search_catalog"}
            store.append_audit({"type": "PROPOSAL", "mission_id": mission_id, "items": items, **out})
            return out
        basket.append((s, int(it.get("qty", 1))))

    if rec.get("revoked"):
        state.setdefault("aborted_missions", [])
        if mission_id not in state["aborted_missions"]:
            state["aborted_missions"].append(mission_id)

    v = _evaluate(rec, basket, state)
    now = int(time.time())
    state.setdefault("proposal_ts", {}).setdefault(mission_id, []).append(now)
    state["proposal_ts"][mission_id] = [t for t in state["proposal_ts"][mission_id] if now - t < 600]
    store.save_gateway_state(state)

    ccy = rec.get("currency")
    total = sum(catalog[s]["price_paise"] * q for s, q in basket)
    lines = [{"sku": s, "qty": q, "unit": _inr(catalog[s]["price_paise"], catalog[s].get("currency")),
              "line": _inr(catalog[s]["price_paise"] * q, catalog[s].get("currency"))} for s, q in basket]
    out = {"decision": v.decision.value, "rule_id": v.rule_id, "reason": v.reason,
           "total": _inr(total, ccy), "lines": lines, "proposal_hash": v.proposal_hash}

    if v.decision == Decision.APPROVE:
        # Unused approvals reserve budget, so two of them can never add up past it.
        spent = store.spent_paise(mission_id)
        sold = _sold_counts()
        committed = spent + _pending_paise(mission_id, now)
        short = []
        for s, q in basket:
            left = _stock_left(s, sold)
            if q > left:
                short.append((s, q, left))
        if committed + total > rec["budget_paise"]:
            out.update(decision="REJECT", rule_id="SPEND",
                       reason=f"{_inr(spent, ccy)} already spent and {_inr(committed - spent, ccy)} held "
                              f"by unused approvals; this basket would take the mission "
                              f"to {_inr(committed + total, ccy)} of {_inr(rec['budget_paise'], ccy)}",
                       hint=f"remaining budget is {_inr(rec['budget_paise'] - committed, ccy)}; "
                            f"place or let expire the approvals you already hold "
                            f"(list_approvals shows them)")
        elif short:
            details = ", ".join(f"{s} (asked {q}, {left} left)" for s, q, left in short)
            hint = "choose another product" if any(left == 0 for _, _, left in short) else "try a smaller quantity"
            out.update(decision="REJECT", rule_id="STOCK", reason=f"not enough stock: {details}",
                       hint=hint)
        else:
            aid = "apv_" + secrets.token_urlsafe(12)
            approvals = store.approvals()
            approvals[aid] = {"mission_id": mission_id, "items": [[s, q] for s, q in basket],
                              "amount_paise": total, "proposal_hash": v.proposal_hash,
                              "expires_at": now + APPROVAL_TTL_S, "used": False}
            store.save_approvals(approvals)
            out.update(approval_id=aid, expires_in_seconds=APPROVAL_TTL_S,
                       next="call place_order with this approval_id")
            if store.database.get() is not None:
                out.update(decision="PENDING", next="Wait for a human decision before place_order")
    elif v.rule_id:
        out["hint"] = {"R1_BUDGET": "choose cheaper items or fewer units",
                       "R2_FORBIDDEN": "that category is forbidden by the mission",
                       "R5_SCOPE": "only the mission's allowed categories can be bought",
                       "R13_ITEM_PRICE": "choose an item at or below the mission's per-item price cap",
                       "R6_RATE_LIMIT": "wait a minute before proposing again",
                       "R9_SIGNATURE": "the mission signature does not verify",
                       "R10_EXPIRY": "the mission expired; ask the user for a new one",
                       "R8_ABORT": "the user revoked this mission"}.get(v.rule_id, "")

    store.append_audit({"type": "PROPOSAL", "mission_id": mission_id,
                        "items": [[s, q] for s, q in basket], "total_paise": total,
                        "decision": out["decision"], "rule_id": out.get("rule_id"),
                        "proposal_hash": v.proposal_hash,
                        "justification": (justification or "")[:500]})
    return out


def tool_list_approvals(mission_id: str) -> dict[str, Any]:
    mission_id = mission_id.strip()
    if not mission_id:
        return {"error": "mission_id must not be blank."}
    rec = store.missions().get(mission_id)
    if rec is None:
        return {"error": f"unknown mission {mission_id}"}
    now = int(time.time())
    if rec.get("revoked") or now >= rec["expires_at"]:
        return {"approvals": []}  # place_order refuses every approval of an inactive mission
    ccy = rec.get("currency")
    reviewed = store.database.get() is not None  # merchant mode: a person decides first
    # Fields are picked one by one, so nothing added to the stored record can leak from here.
    return {"approvals": [
        {"approval_id": aid,
         "decision": "PENDING" if reviewed and a.get("review") != "APPROVED" else "APPROVE",
         "items": [{"sku": s, "qty": q} for s, q in a["items"]],
         "amount_paise": a["amount_paise"], "amount": _inr(a["amount_paise"], ccy),
         **({} if ccy is None else {"currency": ccy}),
         "expires_in_seconds": a["expires_at"] - now}
        for aid, a in sorted(_open_approvals(mission_id, now).items(),
                             key=lambda entry: entry[1]["expires_at"])]}


@dataclass
class _Confirmation:
    """What the person was shown, and what they answered, for one place_order call."""
    shown: tuple[str, int, list[tuple[str, int]]] | None = None  # approval id, total, basket
    message: str = ""
    action: str | None = None


# Set only while a client that can ask its user is calling. Not a tool argument: the agent fills those.
_confirmation: ContextVar[_Confirmation | None] = ContextVar("confirmation", default=None)


def _confirm_refusal(approval_id: str, rec: dict[str, Any], basket: list[tuple[str, int]],
                     total: int) -> dict[str, Any] | None:
    """Refuse a basket that reaches the mission's threshold until the person accepted exactly it."""
    over = rec.get("confirm_over_paise")
    c = _confirmation.get()
    # Once asked, the answer decides, even if the basket has shrunk below the threshold since.
    asked = c is not None and c.shown is not None
    if not asked and (over is None or total < over):
        return None

    def refuse(rule_id: str, reason: str) -> dict[str, Any]:
        return {"status": "REFUSED", "rule_id": rule_id, "reason": reason}

    ccy = rec.get("currency")
    if c is None:
        assert over is not None  # nothing was asked, so the threshold is why we are here
        return refuse("CONFIRM_UNAVAILABLE",
                      f"the user must confirm baskets of {_inr(over, ccy)} or more, and this client "
                      "cannot ask them (it needs MCP form elicitation over stdio)")
    shown = (approval_id, total, basket)
    if c.shown is None:
        assert over is not None
        c.shown = shown
        catalog = _catalog()
        lines = [f"- {q} x {catalog[s]['name']} ({s}): {_inr(catalog[s]['price_paise'] * q, ccy)}"
                 for s, q in basket]
        c.message = "\n".join([f"Place this order for {_inr(total, ccy)}?", *lines,
                               f"Mission {rec['mission_id']}: {rec['intent']}",
                               f"You asked to confirm baskets of {_inr(over, ccy)} or more."])
    if c.action is None:
        return refuse("CONFIRM_PENDING", "waiting for the user to confirm")
    if c.action != "accept":
        return refuse("CONFIRM_REFUSED", "the user did not accept this basket; the approval is "
                                         "unused. Ask them before trying again")
    if c.shown != shown:
        return refuse("CONFIRM_CHANGED", "the basket is not the one the user accepted")
    return None


def tool_place_order(approval_id: str) -> dict[str, Any]:
    catalog = _catalog()
    store.audit_entries()  # Refuse before changing local state.
    if isinstance(approval_id, str):
        approval_id = approval_id.strip()
    approvals = store.approvals()
    a = approvals.get(approval_id)
    now = int(time.time())
    if a is None:
        return {"status": "REFUSED", "reason": "unknown approval_id"}
    if a["used"]:
        return {"status": "REFUSED", "reason": "approval already used"}
    if now >= a["expires_at"]:
        return {"status": "REFUSED", "reason": "approval expired; propose again"}
    if store.database.get() is not None and a.get("review") != "APPROVED":
        return {"status": "REFUSED", "reason": "human review: " + a.get("review", "PENDING")}
    rec = store.missions().get(a["mission_id"])
    if rec is None or rec.get("revoked") or now >= rec["expires_at"]:
        return {"status": "REFUSED", "reason": "mission no longer active"}
    basket = [(s, q) for s, q in a["items"]]
    sold = _sold_counts()
    if any(s not in catalog or q > _stock_left(s, sold) for s, q in basket):
        return {"status": "REFUSED", "reason": "stock no longer available"}
    # Re-check at the money boundary: signature, budget and scope may have changed since approval.
    # This stays the final authority; the reservation in propose_purchase only keeps the agent
    # from being told APPROVE for a basket that cannot be paid.
    v = _evaluate(rec, basket, {"proposal_ts": {}, "aborted_missions": []})
    total = sum(catalog[s]["price_paise"] * q for s, q in basket)
    if v.decision != Decision.APPROVE or total != a["amount_paise"]:
        return {"status": "REFUSED", "reason": f"re-check failed: {v.rule_id or 'amount changed'}"}
    if store.spent_paise(a["mission_id"]) + total > rec["budget_paise"]:
        return {"status": "REFUSED", "reason": "mission budget already used"}
    # After the re-check, so the threshold read here is covered by the verified signature.
    refusal = _confirm_refusal(approval_id, rec, basket, total)
    if refusal is not None:
        return refusal

    a["used"] = True
    approvals[approval_id] = a
    store.save_approvals(approvals)
    oid = "ord_" + secrets.token_hex(6)
    ccy = rec.get("currency")
    order = {"order_id": oid, "mission_id": a["mission_id"], "status": "PAID",
             "provider": "simulated", "payee": MERCHANT,
             "items": [{"sku": s, "qty": q, "name": catalog[s]["name"],
                        "unit_paise": catalog[s]["price_paise"]} for s, q in basket],
             "amount_paise": total, "amount": _inr(total, ccy),
             **({} if ccy is None else {"currency": ccy}),
             "proposal_hash": a["proposal_hash"], "created_at": now}
    orders = store.orders()
    orders[oid] = order
    store.save_orders(orders)
    store.append_audit({"type": "ORDER", "order_id": oid, "mission_id": a["mission_id"],
                        "amount_paise": total, "proposal_hash": a["proposal_hash"]})
    return {**order, "note": "simulated payment; nothing was charged"}


def tool_get_order(order_id: str) -> dict[str, Any]:
    if not isinstance(order_id, str):
        return {"error": "order_id must be text."}
    order_id = order_id.strip()
    if not order_id:
        return {"error": "order_id must not be blank."}
    return store.orders().get(order_id) or {"error": f"unknown order {order_id}"}


def tool_list_orders(mission_id: str | None = None) -> dict[str, Any]:
    if mission_id is not None:
        if not isinstance(mission_id, str):
            return {"error": "mission_id must be text."}
        mission_id = mission_id.strip()
        if not mission_id:
            return {"error": "mission_id must not be blank."}
        if mission_id not in store.missions():
            return {"error": f"unknown mission {mission_id}"}
    os_ = [o for o in store.orders().values() if not mission_id or o["mission_id"] == mission_id]
    return {"orders": sorted(os_, key=lambda o: o["created_at"])}


TOOL_FUNCS: dict[str, Callable[..., Any]] = {
    "search_catalog": tool_search_catalog, "get_product": tool_get_product,
    "list_categories": tool_list_categories, "list_missions": tool_list_missions,
    "propose_purchase": tool_propose_purchase, "list_approvals": tool_list_approvals,
    "place_order": tool_place_order,
    "get_order": tool_get_order, "list_orders": tool_list_orders,
    "get_policy": lambda: POLICY, "verify_audit_log": store.verify_audit,
}

_TOOL_SCHEMAS = {t["name"]: t["inputSchema"] for t in TOOLS}

# ---- resources ----------------------------------------------------------------------------------

# Read-only context a client can show the person without a model turn. Each one returns what the
# matching tool returns, so nothing is visible here that a tool does not already show.
POLICY_URI = "sellable://policy"
AUDIT_URI = "sellable://audit/summary"
MISSION_URI = "sellable://missions/"


def _list_resources() -> list[dict[str, Any]]:
    fixed = [
        {"uri": POLICY_URI, "name": "policy", "title": "Purchase rules",
         "description": "The deterministic rules that gate every purchase."},
        {"uri": AUDIT_URI, "name": "audit-summary", "title": "Audit log summary",
         "description": "Whether the hash chain verifies, and how many entries it has."},
    ]
    missions = [{"uri": MISSION_URI + mission_id, "name": mission_id, "title": f"Mission {mission_id}",
                 "description": rec["intent"]} for mission_id, rec in store.missions().items()]
    return [{**resource, "mimeType": "application/json"} for resource in fixed + missions]


def _list_resource_templates() -> list[dict[str, Any]]:
    return [{
        "uriTemplate": "sellable://missions/{mission_id}",
        "name": "mission",
        "title": "Mission",
        "description": "A signed shopping mission, including its current status.",
        "mimeType": "application/json",
    }]


def _read_resource(uri: str) -> dict[str, Any] | None:
    """The data behind a resource, or None if there is no such resource."""
    if uri == POLICY_URI:
        return TOOL_FUNCS["get_policy"]()
    if uri == AUDIT_URI:
        return TOOL_FUNCS["verify_audit_log"]()
    if uri.startswith(MISSION_URI):
        rec = store.missions().get(uri.removeprefix(MISSION_URI))
        return None if rec is None else _mission_view(rec)
    return None


# ---- JSON-RPC over stdio --------------------------------------------------------------------------

def _result(req_id: Any, result: Any) -> str:
    return json.dumps({"jsonrpc": "2.0", "id": req_id, "result": result}, ensure_ascii=False)


def _error(req_id: Any, code: int, message: str) -> str:
    return json.dumps({"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}})


def _validate_args(schema: dict[str, Any], arguments: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    """Validate and normalize top-level tool arguments against `schema`."""
    props = schema.get("properties", {})
    for key in arguments:
        if key not in props:
            return {}, f"unknown field: {key}"

    required = set(schema.get("required", ()))
    for field in schema.get("required", ()):
        if field not in arguments:
            return {}, f"missing required field: {field}"

    cleaned: dict[str, Any] = {}
    for key, val in arguments.items():
        expected = props[key].get("type")
        if val is None:
            if key in required:
                return {}, f"{key} must be {expected or 'a value'}"
            continue
        if expected == "string":
            if not isinstance(val, str):
                return {}, f"{key} must be string"
            cleaned[key] = val
        elif expected == "number":
            if type(val) is int:
                cleaned[key] = val
            elif type(val) is float:
                if not math.isfinite(val):
                    return {}, f"{key} must be a finite number"
                cleaned[key] = val
            else:
                return {}, f"{key} must be number"
        elif expected == "integer":
            if type(val) is int:
                cleaned[key] = val
            elif type(val) is float:
                if not math.isfinite(val):
                    return {}, f"{key} must be a finite integer"
                if not val.is_integer():
                    return {}, f"{key} must be integer"
                cleaned[key] = int(val)
            else:
                return {}, f"{key} must be integer"
        else:
            cleaned[key] = val
        if expected in ("integer", "number"):
            field = props[key]
            if "minimum" in field and val < field["minimum"]:
                return {}, f"{key} must be at least {field['minimum']}"
            if "maximum" in field and val > field["maximum"]:
                return {}, f"{key} must be at most {field['maximum']}"
    return cleaned, None


def negotiated_version(params: Any) -> str:
    """The protocol version `initialize` answers with: the client's if supported, else ours."""
    asked = params.get("protocolVersion") if isinstance(params, dict) else None
    return asked if asked in SUPPORTED_VERSIONS else SUPPORTED_VERSIONS[0]


def _listed_tools(version: str | None) -> list[dict[str, Any]]:
    """`outputSchema` arrived in 2025-06-18. Versions are dates, so they compare as text.
    A client whose version is not known gets the list without it."""
    if version is None or version < "2025-06-18":
        return TOOLS
    return [{**tool, "outputSchema": OUTPUT_SCHEMAS[tool["name"]]} for tool in TOOLS]


def _handle_resources(req_id: Any, method: str, params: dict[str, Any]) -> str:
    """Answer resource discovery, template discovery, or reads. None changes the store."""
    uri = params.get("uri")
    if method == "resources/read" and not isinstance(uri, str):
        return _error(req_id, -32602, "invalid params: uri must be a string")
    try:
        with store.locked():
            if method == "resources/list":
                return _result(req_id, {"resources": _list_resources()})
            if method == "resources/templates/list":
                return _result(req_id, {"resourceTemplates": _list_resource_templates()})
            data = _read_resource(str(uri))
    except store.StoreError as exc:
        return _error(req_id, -32603, f"resource error: {exc}")
    except Exception:  # same rule as tools/call: details go to stderr, not to the client
        traceback.print_exc(file=sys.stderr)
        return _error(req_id, -32603, "internal error")
    if data is None:
        return _error(req_id, -32002, "resource not found")
    text = json.dumps(data, indent=2, ensure_ascii=False)
    return _result(req_id, {"contents": [{"uri": uri, "mimeType": "application/json", "text": text}]})


def handle_message(msg: dict[str, Any],
                   ask: Callable[[Any, str], str] | None = None,
                   version: str | None = None) -> str | None:
    """Answer one message. `ask(request_id, text)` returns the user's answer; a transport that
    cannot ask leaves it out, and an order that needs an answer is then refused. `version` is
    the protocol version negotiated with this client, if the transport knows it."""
    if not isinstance(msg, dict):  # e.g. a batch array or a bare string on the stdio pipe
        return _error(None, -32600, "invalid request: expected a JSON object")
    method = msg.get("method")
    req_id = msg.get("id")
    if req_id is None:  # notifications need no reply
        return None
    params = msg.get("params")
    if params is not None and not isinstance(params, dict):
        return _error(req_id, -32602, "invalid params: expected an object")
    if method == "initialize":
        return _result(req_id, {"protocolVersion": negotiated_version(params),
                                "capabilities": {"tools": {}, "prompts": {}, "resources": {}},
                                "serverInfo": SERVER_INFO, "instructions": INSTRUCTIONS})
    if method == "ping":
        return _result(req_id, {})
    if method == "prompts/list":
        return _result(req_id, {"prompts": [SHOP_PROMPT]})
    if method == "prompts/get":
        params = params or {}
        if params.get("name") != SHOP_PROMPT["name"]:
            return _error(req_id, -32602, "unknown prompt")
        args = params.get("arguments", {})
        if args is None:
            args = {}
        allowed = {arg["name"] for arg in SHOP_PROMPT["arguments"]}
        if not isinstance(args, dict) or any(
            key not in allowed or not isinstance(value, str) for key, value in args.items()
        ):
            return _error(req_id, -32602, "expected optional strings: goal, mission_id")
        goal = args.get("goal", "").strip() or "Help me shop within a signed mission."
        lines = [f"Goal: {goal}"]
        if mission_id := args.get("mission_id", "").strip():
            lines.append(f"Mission ID: {mission_id}")
        text = "\n".join(lines) + "\n\n" + INSTRUCTIONS
        return _result(req_id, {"messages": [
            {"role": "user", "content": {"type": "text", "text": text}}
        ]})
    if method in ("resources/list", "resources/read", "resources/templates/list"):
        return _handle_resources(req_id, method, params or {})
    if method == "tools/list":
        return _result(req_id, {"tools": _listed_tools(version)})
    if method == "tools/call":
        params = params or {}
        name = params.get("name", "")
        tool = name if isinstance(name, str) and name in TOOL_FUNCS else "<unknown>"
        with observe_tool_call(tool) as obs:
            if not isinstance(name, str):
                return _error(req_id, -32602, "invalid params: tool name must be a string")
            fn = TOOL_FUNCS.get(name)
            if fn is None:
                return _error(req_id, -32602, f"unknown tool: {name}")
            raw_args = params.get("arguments")
            if raw_args is None:
                args = {}
            elif not isinstance(raw_args, dict):
                obs["decision"] = "ERROR"
                return _result(req_id, {
                    "content": [{"type": "text", "text": "arguments must be an object"}],
                    "isError": True,
                })
            else:
                args = raw_args
            schema = _TOOL_SCHEMAS.get(name)
            if name == "propose_purchase":
                for field in (schema or {}).get("required", ()):
                    if field not in args:
                        obs["decision"] = "ERROR"
                        return _result(req_id, {
                            "content": [{"type": "text", "text": f"missing required field: {field}"}],
                            "isError": True,
                        })
            elif schema is not None:
                args, err = _validate_args(schema, args)
                if err is not None:
                    obs["decision"] = "ERROR"
                    return _result(req_id, {
                        "content": [{"type": "text", "text": err}],
                        "isError": True,
                    })
            confirmation = _Confirmation() if ask else None
            token = _confirmation.set(confirmation)
            try:
                with store.locked():
                    out = fn(**args)
                if ask and confirmation and confirmation.shown:
                    # Not under the lock: a person may take minutes. The second run checks it all again.
                    confirmation.action = ask(req_id, confirmation.message)
                    with store.locked():
                        out = fn(**args)
                if isinstance(out, dict):
                    obs["decision"] = (out.get("decision") or out.get("status")
                                       or ("ERROR" if "error" in out else "OK"))
                    obs["rule_id"] = out.get("rule_id")
                else:
                    obs["decision"] = "OK"
                refused = isinstance(out, dict) and (out.get("decision") == "REJECT"
                                                     or out.get("status") == "REFUSED"
                                                     or "error" in out)
                return _result(req_id, {"content": [{"type": "text", "text": json.dumps(
                    out, indent=2, ensure_ascii=False, default=str)}],
                    "structuredContent": out, "isError": bool(refused and "error" in out)})
            except (store.StoreError, store.AuditError) as exc:
                obs["decision"] = "ERROR"
                return _result(req_id, {"content": [{"type": "text", "text": f"tool error: {exc}"}],
                                        "isError": True})
            except Exception:  # report unexpected failures generically; keep details on stderr
                obs["decision"] = "ERROR"
                traceback.print_exc(file=sys.stderr)
                return _result(req_id, {"content": [{"type": "text", "text": "internal error"}],
                                        "isError": True})
            finally:
                _confirmation.reset(token)
    return _error(req_id, -32601, f"method not found: {method}")


def _send(message: str) -> None:
    sys.stdout.write(message + "\n")
    sys.stdout.flush()


def _read_messages() -> Iterator[Any]:
    # Decode one line at a time so a byte that is not UTF-8 is a parse error for that line,
    # not the end of the whole session (the text stream would raise before we could answer).
    for raw in getattr(sys.stdin, "buffer", sys.stdin):
        try:
            line = raw.decode("utf-8") if isinstance(raw, bytes) else raw
        except UnicodeDecodeError:
            _send(_error(None, -32700, "parse error"))
            continue
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except (ValueError, RecursionError):  # bad JSON or a number with too many digits
            _send(_error(None, -32700, "parse error"))
            continue
        yield msg


def _supports_form_elicitation(params: Any) -> bool:
    caps = params.get("capabilities") if isinstance(params, dict) else None
    mode = caps.get("elicitation") if isinstance(caps, dict) else None
    return isinstance(mode, dict) and (not mode or "form" in mode)


class _StdioSession:
    """One client on stdin and stdout, which may be asked a question while its call waits."""

    def __init__(self) -> None:
        self.messages = _read_messages()
        self.waiting: deque[dict[str, Any]] = deque()
        self.can_ask = False
        self.asked = 0
        self.version: str | None = None

    def run(self) -> None:
        while True:
            if self.waiting:
                self.answer(self.waiting.popleft())
                continue
            try:
                msg = next(self.messages)
            except StopIteration:
                return
            self.answer(msg)

    def answer(self, msg: Any) -> None:
        if isinstance(msg, dict):
            if "method" not in msg and ("result" in msg or "error" in msg):
                return  # a late reply to a question that is already closed
            if msg.get("method") == "initialize":
                self.can_ask = _supports_form_elicitation(msg.get("params"))
                self.version = negotiated_version(msg.get("params"))
        resp = handle_message(msg, self.ask if self.can_ask else None, self.version)
        if resp is not None:
            _send(resp)

    def ask(self, call_id: Any, text: str) -> str:
        """Send elicitation/create and read until its reply. Only "accept" lets the order through."""
        self.asked += 1
        ask_id = f"confirm-{self.asked}"
        _send(json.dumps({"jsonrpc": "2.0", "id": ask_id, "method": "elicitation/create", "params": {
            "message": text, "requestedSchema": {"type": "object", "properties": {}}}},
            ensure_ascii=False))
        for msg in self.messages:
            if not isinstance(msg, dict):
                self.answer(msg)
            elif "method" not in msg and msg.get("id") == ask_id:
                result = msg.get("result")
                action = result.get("action") if isinstance(result, dict) else None
                return action if isinstance(action, str) else "invalid"
            elif msg.get("method") == "notifications/cancelled":
                params = msg.get("params")
                cancelled = params.get("requestId") if isinstance(params, dict) else None
                if cancelled is None:
                    continue
                if cancelled == call_id:
                    _send(json.dumps({"jsonrpc": "2.0", "method": "notifications/cancelled",
                                      "params": {"requestId": ask_id}}))
                    return "cancel"
                self.waiting = deque(m for m in self.waiting if m["id"] != cancelled)
            elif msg.get("id") is None or msg.get("method") in (None, "ping"):
                self.answer(msg)
            elif len(self.waiting) < MAX_WAITING:
                self.waiting.append(msg)
            else:
                _send(_error(msg["id"], -32000, "busy: waiting for the user to confirm an order"))
        return "cancel"  # the client went away


_catalog_home = ExitStack()  # keeps the snapshot home active for this command


def read_catalog(path: Path, data: bytes | None = None) -> dict[str, dict[str, Any]]:
    """Read a custom catalog through the shared local CSV reader."""
    from mcp_server import sources

    products = sources.local(path, data=data)
    if not products:
        raise ValueError("catalog is empty")
    return products


def _apply_catalog(path_text: str) -> None:
    from mcp_server import sources

    csv_path = Path(path_text).expanduser()
    path = csv_path.resolve()
    try:
        sources.check_csv_path(csv_path)
        data = path.read_bytes()
        products = read_catalog(path, data)
    except OSError:
        raise SystemExit(f'--catalog: CSV file cannot be read: {csv_path}') from None
    except (UnicodeDecodeError, ValueError) as exc:
        raise SystemExit(f'--catalog: {exc}') from None
    digest = hashlib.sha256(os.fsencode(path) + b'\0' + data).hexdigest()
    base = Path(os.environ.get('SELLABLE_HOME') or Path.home() / '.sellable')
    _catalog_home.enter_context(store.use_home(base / "snapshots" / digest))
    CATALOG.clear()
    CATALOG.update(products)


def _extract_catalog(argv: list[str]) -> list[str]:
    argv = list(argv)
    start = 2 if argv[:2] == ['mission', 'new'] else 1 if argv[:1] == ['serve'] else 0
    if not (start or (argv and (argv[0] == '--catalog' or argv[0].startswith('--catalog=')))):
        return argv
    for index in range(start, len(argv)):
        arg = argv[index]
        if arg == '--':
            break
        if arg == '--catalog':
            if len(argv) <= index + 1:
                raise SystemExit('--catalog requires a CSV path')
            _apply_catalog(argv[index + 1])
            del argv[index:index + 2]
            return argv
        if arg.startswith('--catalog='):
            value = arg.split('=', 1)[1]
            if not value:
                raise SystemExit('--catalog requires a CSV path')
            _apply_catalog(value)
            del argv[index]
            return argv
    return argv


def serve() -> None:
    _StdioSession().run()


def main() -> None:
    # MCP messages are UTF-8; Windows consoles default to a legacy code page that can't encode ₹.
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    argv = _extract_catalog(sys.argv[1:])
    if len(argv) > 1 and argv[0] == "serve":
        import argparse
        ap = argparse.ArgumentParser(prog="sellable-mcp serve")
        ap.add_argument("--http", action="store_true", help="serve over HTTP instead of stdio")
        ap.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
        ap.add_argument("--port", type=int, default=os.environ.get("PORT", 8765))
        ap.add_argument("--sandbox", action="store_true",
                        help="public demo: a throwaway store and signed demo mission per session")
        a = ap.parse_args(argv[1:])
        if not a.http:
            ap.error("--host, --port and --sandbox require --http")
        from mcp_server.http_server import run
        run(a.host, a.port, a.sandbox)
        return
    if argv and argv[0] not in ("serve",):
        from mcp_server.cli import main as cli_main
        raise SystemExit(cli_main(argv))
    serve()


if __name__ == "__main__":
    main()
