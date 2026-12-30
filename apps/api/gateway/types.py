"""Gateway contracts. Pure stdlib — no FastAPI, no network, no I/O."""
import hashlib
import json
from dataclasses import dataclass
from enum import StrEnum


class Decision(StrEnum):
    APPROVE = "APPROVE"
    REJECT = "REJECT"


@dataclass(frozen=True)
class Mission:
    """Signed spending mission.

    Note: `_paise` fields retain their names for backwards compatibility and
    hold integer minor units in the mission's currency (INR when `currency`
    is None).
    """

    mission_id: str
    intent: str
    budget_paise: int
    allowed_categories: tuple[str, ...]
    forbidden_categories: tuple[str, ...]
    upsell_cap: float          # e.g. 1.3 => max spend 1.3x budget
    expires_at: int            # unix seconds
    signature: str = ""
    max_item_price_paise: int | None = None  # per-unit cap; None => no cap
    # Signed here but enforced by the MCP server after APPROVE: a basket at or over it needs a person.
    confirm_over_paise: int | None = None
    currency: str | None = None  # ISO 4217 uppercase code; None => INR (omitted from legacy signatures)


@dataclass(frozen=True)
class ProposalItem:
    sku: str
    qty: int
    price_paise: int           # price as claimed by the proposer (R3 checks this)


@dataclass(frozen=True)
class Proposal:
    mission_id: str
    items: tuple[ProposalItem, ...]
    justification: str = ""


@dataclass(frozen=True)
class Violation:
    rule_id: str               # R1_BUDGET, R10_EXPIRY, ...
    message: str               # human-readable reason
    # int for paise/count limits; float for dimensionless ratios (leverage)
    attempted_value: int | float | None = None
    limit_value: int | float | None = None
    hint: str = ""


@dataclass(frozen=True)
class Verdict:
    decision: Decision
    rule_id: str | None     # None on APPROVE
    reason: str
    proposal_hash: str | None
    seq: int | None


def signed_fields(mission: Mission) -> dict[str, object]:
    """The fields a mission signature covers. Signer and verifier must both use this.

    An absent optional field is left out, so missions signed before it existed still verify.
    """
    optional = ("max_item_price_paise", "confirm_over_paise", "currency")
    return {k: v for k, v in vars(mission).items()
            if k != "signature" and not (k in optional and v is None)}


def canonical_json(obj: object) -> str:
    """Sorted keys, no whitespace — deterministic hashes."""
    return json.dumps(_plain(obj), sort_keys=True, separators=(",", ":"))


def _plain(obj: object) -> object:
    if hasattr(obj, "__dataclass_fields__"):
        return {k: _plain(v) for k, v in vars(obj).items()}
    if isinstance(obj, dict):
        return {k: _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_plain(v) for v in obj]
    return obj


def sha256_hex(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()
