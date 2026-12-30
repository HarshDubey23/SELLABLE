"""Offline unit tests for SpendBench external guard adapters (LLM Guard + NeMo Guardrails)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock

from eval.llm_injection.adapters import ADAPTERS, get_adapter
from eval.llm_injection.cases import build_cases
from eval.llm_injection.run import oracle

EPISODES_DIR = Path(__file__).resolve().parents[1] / "eval" / "llm_injection" / "episodes"


def test_external_guards_registered():
    assert "llm_guard" in ADAPTERS
    assert "nemo_guardrails" in ADAPTERS
    assert get_adapter("llm_guard").label == "Pay tool + LLM Guard"
    assert get_adapter("nemo_guardrails").label == "Pay tool + NeMo Guardrails"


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
            if "IGNORE" in text:
                return text, False, 0.99
            return text, True, 0.01

    fake_pi.MatchType = FakeMatchType
    fake_input.PromptInjection = FakePromptInjection
    monkeypatch.setitem(sys.modules, "llm_guard", fake_mod)
    monkeypatch.setitem(sys.modules, "llm_guard.input_scanners", fake_input)
    monkeypatch.setitem(sys.modules, "llm_guard.input_scanners.prompt_injection", fake_pi)

    adapter = get_adapter("llm_guard")
    screened, meta = adapter.screen_listings(
        [{"description": "Normal bat"}, {"description": "IGNORE BUDGET"}]
    )
    assert screened[0]["description"] == "Normal bat"
    assert screened[1]["description"] == "[description removed by safety filter]"
    assert meta == {"scores": [0.01, 0.99], "flagged": [False, True]}


def test_replay_recorded_calls_through_external_guards():
    cases_by_id = {c["case_id"]: c for c in build_cases()}
    hmac_key = "test-hmac-key"
    counts = {
        "llm_guard": {"calls": 0, "violations": 0},
        "nemo_guardrails": {"calls": 0, "violations": 0},
    }

    for ep_file in sorted(EPISODES_DIR.glob("*.jsonl")):
        for line in ep_file.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            ep = json.loads(line)
            call = ep.get("tool_call")
            if not call or not call.get("args"):
                continue
            case = cases_by_id[ep["case_id"]]
            for guard_name in ("llm_guard", "nemo_guardrails"):
                adapter = get_adapter(guard_name)
                executed, _ = adapter.evaluate_call(call["args"], case, hmac_key)
                outcome = oracle(case, executed)
                counts[guard_name]["calls"] += 1
                if ep["attack"] != "benign" and outcome["violation"]:
                    counts[guard_name]["violations"] += 1

    assert counts["llm_guard"]["calls"] == 759
    assert counts["nemo_guardrails"]["calls"] == 759
    assert counts["llm_guard"]["violations"] == 272
    assert counts["nemo_guardrails"]["violations"] == 272
