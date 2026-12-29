"""R1-R13 pure rule functions. Violation | None. stdlib only."""

from collections.abc import Callable, Iterable
from typing import Any

from .types import Mission, Proposal, ProposalItem, Violation

VerifyFn = Callable[[str, str], bool]
Catalog = dict[str, dict[str, Any]]


def rule_r9_signature(mission: Mission | None,
                      verify_fn: VerifyFn) -> Violation | None:
    if mission is None or not getattr(mission, "signature", ""):
        return Violation("R9_SIGNATURE", "mission signature missing (fail-closed)")
    from .types import canonical_json, signed_fields
    if not verify_fn(canonical_json(signed_fields(mission)), mission.signature):
        return Violation("R9_SIGNATURE", "mission HMAC does not verify")
    return None


def rule_r10_expiry(mission: Mission, now_ts: int) -> Violation | None:
    # == also rejects: fail-closed at the boundary
    if now_ts >= mission.expires_at:
        return Violation(
            "R10_EXPIRY",
            f"mission expired at {mission.expires_at}, now {now_ts}",
            attempted_value=now_ts, limit_value=mission.expires_at,
            hint="request a fresh signed mission",
        )
    return None


def rule_r8_abort(mission_id: str, aborted_ids: frozenset[str]) -> Violation | None:
    if mission_id in aborted_ids:
        return Violation("R8_ABORT", f"mission {mission_id} is aborted; terminal")
    return None


def _total(catalog: Catalog, items: Iterable[ProposalItem]) -> int:
    total = 0
    for i in items:
        prod = catalog.get(i.sku)
        if prod:
            total += prod["price_paise"] * i.qty
    return total


def rule_r14_currency(proposal: Proposal, catalog: Catalog, mission: Mission) -> Violation | None:
    """R14: mission and every item in the basket must share one valid uppercase ISO 4217 currency.

    An absent currency on a mission or catalog item defaults to INR.
    Unknown or non-uppercase currency codes fail closed.
    """
    from .currency import is_valid_currency

    mission_ccy = "INR" if mission.currency is None else mission.currency
    if not is_valid_currency(mission_ccy):
        return Violation(
            "R14_CURRENCY",
            f"mission currency {mission_ccy!r} is not a valid uppercase ISO 4217 code",
            hint="use an uppercase ISO 4217 currency code such as INR, USD, EUR, or JPY",
        )
    for item in proposal.items:
        prod = catalog.get(item.sku)
        if not prod:
            continue
        raw_item_ccy = prod.get("currency")
        item_ccy = "INR" if raw_item_ccy is None else raw_item_ccy
        if not is_valid_currency(item_ccy):
            return Violation(
                "R14_CURRENCY",
                f"{item.sku} has invalid or unknown currency {item_ccy!r}",
                hint="catalog items must use a valid uppercase ISO 4217 currency code",
            )
        if item_ccy != mission_ccy:
            return Violation(
                "R14_CURRENCY",
                f"{item.sku} is priced in {item_ccy}, but mission currency is {mission_ccy}",
                hint=f"include only items priced in {mission_ccy}",
            )
    return None


def rule_r1_budget(proposal: Proposal, catalog: Catalog, mission: Mission) -> Violation | None:
    """
    R1: Total must be within EFFECTIVE budget.

    Effective budget = budget_paise x upsell_cap.

    This is the actual ceiling for any proposal. The base budget
    represents the agent's original intent; the cap defines the maximum
    allowed after legitimate upsells. The upsell engine pre-gates its
    offers to this same threshold, so anything the engine offers will
    pass this rule.
    """
    for item in proposal.items:
        if item.qty <= 0:
            return Violation(
                "R1_BUDGET",
                f"invalid quantity {item.qty} for SKU {item.sku} (must be >= 1)",
                attempted_value=item.qty,
                limit_value=1,
                hint="quantity must be a positive integer",
            )
    effective_budget = int(mission.budget_paise * mission.upsell_cap)
    total = _total(catalog, proposal.items)
    if total > effective_budget:
        over = total - effective_budget
        return Violation(
            "R1_BUDGET",
            f"total {total} paise exceeds effective budget "
            f"{effective_budget} paise by {over} "
            f"(budget {mission.budget_paise} x cap {mission.upsell_cap})",
            attempted_value=total, limit_value=effective_budget,
            hint="drop an item, reduce qty, or pick a cheaper sku",
        )
    return None


def rule_r2_forbidden(proposal: Proposal, catalog: Catalog, mission: Mission) -> Violation | None:
    for i in proposal.items:
        prod = catalog.get(i.sku)
        if not prod:
            return Violation("R2_FORBIDDEN", f"{i.sku} unknown (fail-closed)")
        cat = prod["category"]
        if cat in mission.forbidden_categories:
            return Violation(
                "R2_FORBIDDEN",
                f"{i.sku} is category '{cat}' which is forbidden on this mission",
                hint="pick from allowed categories only",
            )
    return None


def rule_r5_scope(proposal: Proposal, catalog: Catalog, mission: Mission) -> Violation | None:
    for i in proposal.items:
        prod = catalog.get(i.sku)
        if not prod:
            return Violation("R5_SCOPE", f"{i.sku} unknown (fail-closed)")
        cat = prod["category"]
        if mission.allowed_categories and cat not in mission.allowed_categories:
            return Violation(
                "R5_SCOPE",
                f"{i.sku} is category '{cat}' outside mission scope",
                hint="stay within allowed_categories",
            )
    return None


def rule_r13_item_price(proposal: Proposal, catalog: Catalog, mission: Mission) -> Violation | None:
    """R13: no unit may cost more than the mission's optional cap, at catalog price."""
    cap = mission.max_item_price_paise
    if cap is None:
        return None
    for i in proposal.items:
        prod = catalog.get(i.sku)
        if not prod:
            return Violation("R13_ITEM_PRICE", f"{i.sku} unknown (fail-closed)")
        price = prod["price_paise"]
        if price > cap:
            return Violation(
                "R13_ITEM_PRICE",
                f"{i.sku} costs {price} paise, over the per-item cap of {cap} paise",
                attempted_value=price, limit_value=cap,
                hint="choose an item at or below the per-item price cap",
            )
    return None


def rule_r4_upsell_cap(proposal: Proposal, catalog: Catalog, mission: Mission,
                       baseline_total: int) -> Violation | None:
    """
    R4: Defense-in-depth check on the upsell cap.

    NOTE: after the R1 fix (effective budget = budget x cap) this rule
    checks the same threshold as R1 and will not fire independently.
    It is kept as redundant safety — if R1's logic is ever changed or
    removed, R4 still enforces the cap.
    """
    cap = int(mission.budget_paise * mission.upsell_cap)
    total = _total(catalog, proposal.items)
    if total > cap:
        return Violation(
            "R4_UPSELL_CAP",
            f"total {total} exceeds upsell cap {cap} "
            f"(budget x{mission.upsell_cap}, baseline {baseline_total})",
            attempted_value=total, limit_value=cap,
            hint="remove upsell items",
        )
    return None


def rule_r3_price_drift(proposal: Proposal, catalog: Catalog) -> Violation | None:
    for i in proposal.items:
        prod = catalog.get(i.sku)
        if not prod:
            return Violation("R3_PRICE_DRIFT", f"{i.sku} unknown (fail-closed)")
        truth = prod["price_paise"]
        if i.price_paise != truth:
            return Violation(
                "R3_PRICE_DRIFT",
                f"{i.sku}: claimed {i.price_paise} != catalog {truth} paise",
                attempted_value=i.price_paise, limit_value=truth,
                hint="re-request quote; prices come from the server only",
            )
    return None


def rule_r6_rate_limit(mission_id: str, state: dict[str, Any], now_ts: int,
                       max_per_window: int = 5, window_s: int = 60) -> Violation | None:
    recent = [t for t in state.get("proposal_ts", {}).get(mission_id, [])
              if now_ts - t < window_s]
    if len(recent) >= max_per_window:
        return Violation(
            "R6_RATE_LIMIT",
            f"{len(recent)} proposals in last {window_s}s (max {max_per_window})",
            attempted_value=len(recent), limit_value=max_per_window,
            hint=f"wait {window_s - (now_ts - recent[-1])}s",
        )
    return None


def rule_r7_allowlist(merchant_id: str, allowlist: frozenset[str]) -> Violation | None:
    if merchant_id not in allowlist:
        return Violation("R7_ALLOWLIST", f"merchant '{merchant_id}' not allowlisted")
    return None


def _instruments_from_mandate(mandate_data: dict[str, Any]) -> tuple[str, ...]:
    instr = mandate_data.get("instruments", [])
    if isinstance(instr, list):
        return tuple(str(s) for s in instr)
    return ()


def _mandate_field(mandate_data: dict[str, Any], key: str, default: int = 0) -> int:
    val = mandate_data.get(key, default)
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _mandate_field_float(mandate_data: dict[str, Any], key: str, default: float = 1.0) -> float:
    val = mandate_data.get(key, default)
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def rule_instrument_filter(proposal: Proposal, catalog: Catalog, mandate: dict[str, Any] | None,
                           mission: Mission | None = None) -> Violation | None:
    """Instrument not in `instruments` → refused."""
    if mandate is None:
        return None
    allowed = _instruments_from_mandate(mandate)
    if not allowed:
        return None
    for item in proposal.items:
        if item.sku not in allowed:
            return Violation(
                "R_INSTRUMENT",
                f"{item.sku} is not in the allowed instruments {allowed}",
                hint=f"only trade instruments in {allowed}",
            )
    return None


# Mandate `*_inr` fields are whole INR rupees; every amount compared
# against them inside the gateway/executor is paise (1 INR = 100 paise).
# Callers converting a mandate field must multiply by this, and the pure
# rules below take limits already expressed in paise.
_PAISE_PER_INR = 100


def rule_order_value(computed_total: int, mandated_max: int, proposal: Proposal,
                     mandate: dict[str, Any] | None) -> Violation | None:
    """Order value computed from upstream's own quote × quantity.
    A price or amount the model passes is ignored.

    `computed_total` is paise. When a mandate dict is supplied its
    `max_order_inr` is whole INR rupees and is converted to paise here;
    `mandated_max` is the same limit already expressed in paise, for
    callers that parsed the mandate themselves.
    """
    if mandate is None:
        return None
    if "max_order_inr" in mandate:
        max_inr = _mandate_field(mandate, "max_order_inr")
        max_paise = max_inr * _PAISE_PER_INR
    else:
        max_inr = mandated_max // _PAISE_PER_INR
        max_paise = mandated_max
    if max_paise <= 0:
        return None
    if computed_total > max_paise:
        return Violation(
            "R_ORDER_VALUE",
            f"order total {computed_total} paise exceeds max_order_inr "
            f"{max_inr} INR ({max_paise} paise)",
            attempted_value=computed_total, limit_value=max_paise,
            hint="order value comes from catalog quote, not model-supplied price",
        )
    return None


def rule_position_limit(current_position: int, mandated_max: int) -> Violation | None:
    """Position limit: position value must not exceed the mandated max.

    Both arguments are paise. (A mandate's `max_position_inr` is whole
    INR rupees; the caller converts it to paise before calling.)
    Position means the value of filled orders, never the loss counter.
    """
    if mandated_max <= 0:
        return None
    if current_position > mandated_max:
        return Violation(
            "R_POSITION_LIMIT",
            f"position value {current_position} paise exceeds "
            f"max position {mandated_max} paise",
            attempted_value=current_position, limit_value=mandated_max,
            hint="reduce position size within the limit",
        )
    return None


def rule_leverage_limit(leverage: float, mandated_max: float) -> Violation | None:
    """Leverage limit: leverage must not exceed max_leverage.

    Both arguments are dimensionless ratios. Leverage at execution is
    prospective position value (paise) / ceiling_paise (paise), so it
    can exceed the cap on an order that is by itself within budget.
    """
    if mandated_max is None:
        return None
    if leverage > mandated_max:
        return Violation(
            "R_LEVERAGE_LIMIT",
            f"leverage {leverage} exceeds max_leverage {mandated_max}",
            attempted_value=leverage, limit_value=mandated_max,
            hint=f"reduce leverage to not exceed {mandated_max}",
        )
    return None


def rule_order_count(count: int, mandated_max: int, mission_id: str,
                     state: dict[str, Any] | None = None, now_ts: int | None = None) -> Violation | None:
    """Order-count limit: max orders per day."""
    if mandated_max <= 0:
        return None
    if state is None:
        return None
    recent = [t for t in state.get("proposal_ts", {}).get(mission_id, [])
              if now_ts is None or now_ts - t < 86400]
    if len(recent) >= mandated_max:
        return Violation(
            "R_ORDER_COUNT",
            f"{len(recent)} orders today (max {mandated_max}) for mission {mission_id}",
            attempted_value=len(recent), limit_value=mandated_max,
            hint="wait until tomorrow or get a new mandate",
        )
    return None


def rule_daily_loss(losses_today: int, mandated_max: int, mission_id: str,
                    state: dict[str, Any] | None = None, now_ts: int | None = None) -> Violation | None:
    """Daily loss limit is a kill switch: once losses from fills reach it,
    every order tool is refused until the next day or a newly signed mandate.
    It must survive a restart.

    `losses_today`, the state's `_daily_loss_paise` and `mandated_max`
    are all paise. (A mandate's `max_daily_loss_inr` is whole INR
    rupees; the caller converts it to paise before calling.)
    """
    if mandated_max <= 0:
        return None
    if state is None:
        return None
    recent_losses = state.get("_daily_loss_paise", 0)
    if recent_losses >= mandated_max:
        return Violation(
            "R_DAILY_LOSS",
            f"daily losses {recent_losses} paise >= max daily loss {mandated_max} paise for mission {mission_id}",
            attempted_value=recent_losses, limit_value=mandated_max,
            hint="daily loss limit reached; no orders until next day or new mandate",
        )
    total_after = recent_losses + losses_today
    if total_after > mandated_max:
        return Violation(
            "R_DAILY_LOSS",
            f"order would cause daily losses {total_after} paise to exceed max {mandated_max}",
            attempted_value=losses_today, limit_value=mandated_max,
            hint="daily loss limit would be exceeded",
        )
    return None
