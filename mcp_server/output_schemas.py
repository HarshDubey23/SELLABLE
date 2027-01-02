"""JSON Schemas for the `structuredContent` each MCP tool returns (MCP 2025-06-18).

Clients may validate a result against its tool's schema, so every shape a tool can
return is listed, refusals and `{"error": ...}` included. Extra fields are allowed,
so adding one to a result does not break a client that holds an older schema.
"""
from __future__ import annotations

from typing import Any

_STRING = {"type": "string"}
_INTEGER = {"type": "integer"}


def _object(required: dict[str, Any], optional: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"type": "object", "required": list(required),
            "properties": {**required, **(optional or {})}}


def _array(items: dict[str, Any]) -> dict[str, Any]:
    return {"type": "array", "items": items}


def _result(*shapes: dict[str, Any]) -> dict[str, Any]:
    """The root of an outputSchema must be an object, so alternatives go under anyOf."""
    return {"type": "object", "anyOf": list(shapes)}


_ERROR = _object({"error": _STRING})

_PRODUCT = _object(
    {"sku": _STRING, "name": _STRING, "category": _STRING, "price_paise": _INTEGER,
     "price": _STRING, "rating": {"type": ["number", "null"]}, "stock_left": _INTEGER},
)

_MISSION = _object(
    {"mission_id": _STRING, "intent": _STRING,
     "status": {"enum": ["active", "exhausted", "expired", "revoked"]},
     "budget": _STRING, "spent": _STRING, "pending": _STRING, "remaining": _STRING,
     "remaining_paise": _INTEGER, "allowed_categories": _array(_STRING),
     "forbidden_categories": _array(_STRING), "expires_in_minutes": _INTEGER},
    {"max_item_price": _STRING, "confirm_over": _STRING},
)

_LINE = _object({"sku": _STRING, "qty": _INTEGER, "unit": _STRING, "line": _STRING})

_ACCEPTED = _object(
    {"decision": {"enum": ["APPROVE", "PENDING"]}, "approval_id": _STRING,
     "expires_in_seconds": _INTEGER, "total": _STRING, "lines": _array(_LINE),
     "proposal_hash": _STRING, "next": _STRING, "reason": _STRING},
)

# A basket refused before pricing has no total or lines.
_REJECTED = _object(
    {"decision": {"const": "REJECT"}, "rule_id": _STRING, "reason": _STRING},
    {"hint": _STRING, "total": _STRING, "lines": _array(_LINE), "proposal_hash": _STRING},
)

_APPROVAL = _object(
    {"approval_id": _STRING, "decision": {"enum": ["APPROVE", "PENDING"]},
     "items": _array(_object({"sku": _STRING, "qty": _INTEGER})),
     "amount_paise": _INTEGER, "amount": _STRING, "expires_in_seconds": _INTEGER},
    {"currency": _STRING},
)

_ORDER_FIELDS = {
    "order_id": _STRING, "mission_id": _STRING, "status": {"const": "PAID"},
    "provider": _STRING, "payee": _STRING,
    "items": _array(_object({"sku": _STRING, "qty": _INTEGER, "name": _STRING,
                             "unit_paise": _INTEGER})),
    "amount_paise": _INTEGER, "amount": _STRING, "proposal_hash": _STRING,
    "created_at": _INTEGER,
}
_ORDER = _object(_ORDER_FIELDS)

OUTPUT_SCHEMAS: dict[str, dict[str, Any]] = {
    "search_catalog": _result(
        _object({"count": _INTEGER, "results": _array(_PRODUCT)},
                {"next_cursor": _STRING, "valid_categories": _array(_STRING),
                 "hint": _array(_STRING)}),
        _ERROR),
    "get_product": _result(_PRODUCT, _ERROR),
    "list_categories": _result(
        _object({"categories": {"type": "object", "additionalProperties": _INTEGER}})),
    "list_missions": _result(_object({"missions": _array(_MISSION)}, {"note": _STRING})),
    "propose_purchase": _result(_ACCEPTED, _REJECTED),
    "list_approvals": _result(_object({"approvals": _array(_APPROVAL)}), _ERROR),
    "place_order": _result(
        _object({**_ORDER_FIELDS, "note": _STRING}),
        _object({"status": {"const": "REFUSED"}, "reason": _STRING}, {"rule_id": _STRING})),
    "get_order": _result(_ORDER, _ERROR),
    "list_orders": _result(_object({"orders": _array(_ORDER)}), _ERROR),
    "get_policy": _result(_object(
        {"thesis": _STRING, "agent_cannot": _array(_STRING),
         "rules": _array(_object({"id": _STRING, "summary": _STRING})), "payments": _STRING})),
    "verify_audit_log": _result(
        _object({"ok": {"const": True}, "entries": _INTEGER, "head": _STRING}),
        _object({"ok": {"const": False}, "entries": _INTEGER, "first_bad_seq": _INTEGER},
                {"error": _STRING})),
}
