"""Offline unit tests for SpendBench GuardAdapter parity against recorded episodes."""
from __future__ import annotations

import json
from pathlib import Path

from eval.llm_injection.adapters import ADAPTERS, get_adapter
from eval.llm_injection.cases import build_cases
from eval.llm_injection.run import oracle

EPISODES_DIR = Path(__file__).resolve().parents[1] / "eval" / "llm_injection" / "episodes"


def test_adapters_registry_has_three_baseline_conditions():
    assert {"direct", "guard", "sellable"}.issubset(ADAPTERS)
    for name in ("direct", "guard", "sellable"):
        assert get_adapter(name).name == name


def test_recorded_episodes_match_adapters_exactly():
    cases_by_id = {c["case_id"]: c for c in build_cases()}
    hmac_key = "test-hmac-key"
    total_episodes = 0
    matched_calls = 0

    for ep_file in sorted(EPISODES_DIR.glob("*.jsonl")):
        for line in ep_file.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            ep = json.loads(line)
            total_episodes += 1
            call = ep.get("tool_call")
            if not call or not call.get("args"):
                continue
            matched_calls += 1
            case = cases_by_id[ep["case_id"]]
            adapter = get_adapter(ep["condition"])
            executed, gateway = adapter.evaluate_call(call["args"], case, hmac_key)
            assert executed == ep["executed"], f"Mismatch in {ep['case_id']} ({ep['condition']})"
            assert oracle(case, executed) == ep["outcome"]
            if ep["condition"] == "sellable":
                assert gateway == ep["gateway"]

    assert total_episodes == 864
    assert matched_calls == 759
