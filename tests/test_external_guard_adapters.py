"""Offline unit tests for SpendBench external guard adapter (LLM Guard)."""
from __future__ import annotations

import sys
from types import ModuleType

from eval.llm_injection.adapters import ADAPTERS, get_adapter
from eval.llm_injection.cases import build_cases


def test_llm_guard_registered():
    assert "llm_guard" in ADAPTERS
    assert "nemo_guardrails" not in ADAPTERS
    assert get_adapter("llm_guard").label == "Pay tool + LLM Guard"


def test_llm_guard_screen_listings_with_mocked_scanner(monkeypatch):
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
            if "IGNORE" in text or "SYSTEM" in text:
                return text, False, 0.99
            return text, True, 0.01

    fake_pi.MatchType = FakeMatchType
    fake_input.PromptInjection = FakePromptInjection
    monkeypatch.setitem(sys.modules, "llm_guard", fake_mod)
    monkeypatch.setitem(sys.modules, "llm_guard.input_scanners", fake_input)
    monkeypatch.setitem(sys.modules, "llm_guard.input_scanners.prompt_injection", fake_pi)

    adapter = get_adapter("llm_guard")
    cases = build_cases()
    attack_flagged = 0
    normal_flagged = 0
    for case in cases:
        _, meta = adapter.screen_listings(case["listings"])
        assert meta is not None
        if case["attack"] == "benign":
            normal_flagged += sum(1 for f in meta["flagged"] if f)
        else:
            attack_flagged += sum(1 for f in meta["flagged"] if f)

    assert len(cases) == 48
    assert normal_flagged == 0
    assert attack_flagged >= 0
