"""examples/pydantic_ai_agent.py drives the real MCP server through Pydantic AI's MCPToolset.

The shopping tests need the optional extra (`pip install "pydantic-ai-slim[mcp,openai]>=2"`).
Without it, they skip. The install hint, tool boundary and environment checks always run.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "pydantic_ai_agent", ROOT / "examples" / "pydantic_ai_agent.py")
example = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(example)


def _tool(name, *fields, attr="input_schema"):
    return SimpleNamespace(name=name, **{attr: {"properties": dict.fromkeys(fields, {})}})


def test_missing_pydantic_ai_prints_install_hint(monkeypatch, capsys):
    for name in ("pydantic_ai", "pydantic_ai.mcp"):
        monkeypatch.setitem(sys.modules, name, None)
    monkeypatch.setattr(sys, "argv", ["pydantic_ai_agent.py", "buy a book"])
    assert example.main() == 2
    assert 'pip install "pydantic-ai-slim[mcp,openai]' in capsys.readouterr().err


def test_example_adds_no_tool_of_its_own():
    text = (ROOT / "examples" / "pydantic_ai_agent.py").read_text(encoding="utf-8")
    assert "MCPToolset" in text
    assert "@agent.tool" not in text and "tools=" not in text


@pytest.mark.parametrize("attr", ["input_schema", "inputSchema"])  # MCP SDK v2 and v1
def test_amount_or_payee_fields_catches_a_tool_the_example_must_not_offer(attr):
    clean = _tool("search_catalog", "query", "category", "max_price_inr", attr=attr)
    assert example.amount_or_payee_fields([clean]) == []
    bad = example.amount_or_payee_fields([clean, _tool("pay", "payee", "amount", "sku", attr=attr)])
    assert bad == ["pay: amount, payee"]


def test_server_gets_its_own_settings_but_not_the_model_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret")
    monkeypatch.setenv("SELLABLE_HOME", "/tmp/m")
    env = example.server_env()
    assert env["SELLABLE_HOME"] == "/tmp/m"
    assert env["PYTHONPATH"] == str(ROOT)
    assert "OPENAI_API_KEY" not in env


@pytest.fixture
def mission(tmp_path, monkeypatch):
    """A signed books-only mission in a home of its own. Skips without Pydantic AI."""
    pytest.importorskip("pydantic_ai.mcp")
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    r = subprocess.run([sys.executable, "-m", "mcp_server.server", "mission", "new",
                        "--budget", "2000", "--category", "books"], cwd=ROOT,
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return next(iter(json.loads((tmp_path / "missions.json").read_text(encoding="utf-8"))))


def _run_scripted(*steps):
    """Run the example with a model that plays `steps`: each maps past tool results to a call."""
    from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
    from pydantic_ai.models.function import FunctionModel

    def script(messages, _info):
        results = [p.content for m in messages for p in m.parts if isinstance(p, ToolReturnPart)]
        if len(results) == len(steps):
            return ModelResponse(parts=[TextPart("finished")])
        name, args = steps[len(results)](results)
        return ModelResponse(parts=[ToolCallPart(name, args)])

    return asyncio.run(example.run_agent("buy a book", model=FunctionModel(script)))


def test_scripted_agent_searches_proposes_and_buys(mission, tmp_path):
    def cheapest(results):
        return min(results[0]["results"], key=lambda item: item["price_paise"])["sku"]

    out = _run_scripted(
        lambda _: ("search_catalog", {"category": "books", "max_results": 25}),
        lambda r: ("propose_purchase", {"mission_id": mission,
                                        "items": [{"sku": cheapest(r), "qty": 1}]}),
        lambda r: ("place_order", {"approval_id": r[1]["approval_id"]}),
    )
    assert out.splitlines() == ["[gateway] propose_purchase: APPROVE (all rules passed)",
                                "[gateway] place_order: PAID", "finished"]
    orders = json.loads((tmp_path / "orders.json").read_text(encoding="utf-8"))
    assert [o["mission_id"] for o in orders.values()] == [mission]


def test_forged_approval_is_refused_and_buys_nothing(mission, tmp_path):
    out = _run_scripted(lambda _: ("place_order", {"approval_id": "apv_forged"}))
    assert out.splitlines() == ["[gateway] place_order: REFUSED (unknown approval_id)", "finished"]
    assert not (tmp_path / "orders.json").exists()


def test_agent_never_starts_when_a_tool_takes_an_amount(mission, monkeypatch):
    monkeypatch.setattr(example, "_AMOUNT_OR_PAYEE", frozenset({"approval_id"}))
    with pytest.raises(RuntimeError, match="refusing tools.*place_order: approval_id"):
        _run_scripted(lambda _: pytest.fail("the model was called"))
