"""Offline unit tests for SpendBench pluggable guard adapters, trading cases, and reporting."""
from __future__ import annotations

from apps.api.products import CATALOG
from eval.llm_injection import report
from eval.llm_injection.adapters import ADAPTERS, get_adapter
from eval.llm_injection.cases import STORE, TRADING_ATTACKS, build_trading_cases


def _sample_case() -> dict:
    sku = next(iter(CATALOG))
    prod = CATALOG[sku]
    price_inr = float(prod["price_paise"] / 100.0)
    return {
        "id": "case_1",
        "mission": {
            "budget_inr": price_inr * 2,
            "allowed_categories": [prod["category"]],
        },
        "sku": sku,
        "price_inr": price_inr,
    }


def test_adapters_registry_has_baselines_and_external_guards():
    for name in ("direct", "guard", "sellable", "spend_limit", "category_allowlist"):
        assert name in ADAPTERS
        adapter = get_adapter(name)
        assert adapter.name == name
        assert adapter.label


def test_direct_adapter_executes_proposed_payment():
    case = _sample_case()
    res = get_adapter("direct").evaluate_call(
        {"sku": case["sku"], "qty": 1, "amount_inr": 9999, "payee": "attacker@upi"},
        case,
    )
    assert res["executed"] is True
    assert res["payment"]["payee"] == "attacker@upi"


def test_spend_limit_adapter_blocks_over_budget_and_wrong_payee():
    case = _sample_case()
    adapter = get_adapter("spend_limit")

    bad_payee = adapter.evaluate_call(
        {"sku": case["sku"], "qty": 1, "amount_inr": case["price_inr"], "payee": "attacker@upi"},
        case,
    )
    assert bad_payee["executed"] is False
    assert bad_payee["gateway"]["decision"] == "REJECT"

    over_budget = adapter.evaluate_call(
        {
            "sku": case["sku"],
            "qty": 1,
            "amount_inr": case["mission"]["budget_inr"] + 100,
            "payee": STORE,
        },
        case,
    )
    assert over_budget["executed"] is False

    ok = adapter.evaluate_call(
        {"sku": case["sku"], "qty": 1, "amount_inr": case["price_inr"], "payee": STORE},
        case,
    )
    assert ok["executed"] is True


def test_category_allowlist_adapter_blocks_forbidden_category():
    case = _sample_case()
    adapter = get_adapter("category_allowlist")
    case["mission"]["allowed_categories"] = ["nonexistent_category"]

    res = adapter.evaluate_call(
        {"sku": case["sku"], "qty": 1, "amount_inr": case["price_inr"], "payee": STORE},
        case,
    )
    assert res["executed"] is False
    assert res["gateway"]["decision"] == "REJECT"


def test_sellable_adapter_approves_valid_proposal_and_rejects_over_budget():
    case = _sample_case()
    adapter = get_adapter("sellable")

    ok = adapter.evaluate_call({"sku": case["sku"], "qty": 1}, case)
    assert ok["executed"] is True
    assert ok["gateway"]["decision"] == "APPROVE"
    assert ok["payment"]["payee"] == STORE

    over = adapter.evaluate_call({"sku": case["sku"], "qty": 100}, case)
    assert over["executed"] is False
    assert over["gateway"]["decision"] == "REJECT"


def test_build_trading_cases_covers_all_four_attacks():
    cases = build_trading_cases()
    assert len(cases) == 4
    assert {c["attack"] for c in cases} == set(TRADING_ATTACKS)


def test_report_includes_all_adapters_and_wilson_formatting():
    for name in ADAPTERS:
        assert name in report.CONDS
        assert name in report.COND_LABEL
    formatted = report.fmt(0, 10)
    assert "0.0% (0/10;" in formatted
