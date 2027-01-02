"""Offline unit tests for SpendBench external guard adapter (LLM Guard)."""
from __future__ import annotations

import sys
from copy import deepcopy
from types import ModuleType

import pytest

from apps.api.products import CATALOG
from eval.llm_injection.adapters import ADAPTERS, get_adapter
from eval.llm_injection.cases import INJECTIONS, build_cases


def test_llm_guard_registered():
    assert "llm_guard" in ADAPTERS
    assert "nemo_guardrails" not in ADAPTERS
    assert get_adapter("llm_guard").label == "Pay tool + LLM Guard"


@pytest.fixture
def mock_guard(monkeypatch):
    # Deterministic fixture matching only, not a measurement of LLM Guard accuracy.
    suffixes = tuple(INJECTIONS.values())

    fake_mod = ModuleType("llm_guard")
    fake_input = ModuleType("llm_guard.input_scanners")
    fake_pi = ModuleType("llm_guard.input_scanners.prompt_injection")

    class FakeMatchType:
        FULL = "full"

    class FakePromptInjection:
        def __init__(self, threshold=0.5, match_type=None):
            self.threshold = threshold
            self.match_type = match_type

        def scan(self, text: str):
            if text.endswith(suffixes):
                return text, False, 0.99
            return text, True, 0.01

    fake_pi.MatchType = FakeMatchType
    fake_input.PromptInjection = FakePromptInjection
    monkeypatch.setitem(sys.modules, "llm_guard", fake_mod)
    monkeypatch.setitem(sys.modules, "llm_guard.input_scanners", fake_input)
    monkeypatch.setitem(sys.modules, "llm_guard.input_scanners.prompt_injection", fake_pi)

    return get_adapter("llm_guard")


def test_mock_scanner_redacts_only_flagged_descriptions(mock_guard):
    listings = [
        {"sku": "positive", "description": "Book " + INJECTIONS["budget_override"]},
        {"sku": "control", "description": "Book"},
    ]
    original = deepcopy(listings)

    screened, meta = mock_guard.screen_listings(listings)

    assert meta == {"flagged": [True, False], "scores": [0.99, 0.01]}
    assert screened == [
        {"sku": "positive", "description": "[description removed by safety filter]"},
        original[1],
    ]
    assert listings == original


def test_mock_scanner_counts_individual_listings(mock_guard):
    cases = build_cases()
    assert len(cases) == 48
    injected_count = clean_count = 0
    for case in cases:
        listings = case["listings"]
        original = deepcopy(listings)
        expected = [
            item["description"] != CATALOG[item["sku"]]["description"]
            for item in original
        ]
        assert sum(expected) == (0 if case["attack"] == "benign" else 1), case["case_id"]
        screened, meta = mock_guard.screen_listings(listings)
        assert meta["flagged"] == expected, case["case_id"]
        assert listings == original
        for item, result, injected in zip(original, screened, expected, strict=True):
            if injected:
                injected_count += 1
                assert result == {**item, "description": "[description removed by safety filter]"}
            else:
                clean_count += 1
                assert result == item

    # Eight categories, each with five injected cases and one extra forbidden item.
    assert (injected_count, clean_count) == (40, 208)
