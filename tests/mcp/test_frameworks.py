"""Tests for optional framework adapter install extras and error hints."""
import builtins
import json
import sys
import tomllib
import types
from pathlib import Path

import pytest

from mcp_server.frameworks import tools

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    ("framework", "module_name", "extra"),
    [
        ("langchain", "langchain_core.tools", "langchain"),
        ("crewai", "crewai.tools", "crewai"),
        ("openai", "agents", "openai-agents"),
    ],
)
def test_missing_framework_raises_install_hint(monkeypatch, framework, module_name, extra):
    real_import = builtins.__import__

    def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == module_name or name.startswith(module_name + "."):
            raise ModuleNotFoundError(f"No module named {name!r}", name=name)
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    monkeypatch.delitem(sys.modules, module_name, raising=False)

    with pytest.raises(ImportError) as exc_info:
        tools(object(), framework)

    assert f"sellable-mcp[{extra}]" in str(exc_info.value)


def test_unknown_framework_raises_value_error():
    with pytest.raises(ValueError, match="Expected langchain, crewai or openai"):
        tools(object(), "unknown")


def test_tools_wraps_client_methods_with_adapter(monkeypatch):
    class FakeClient:
        def missions(self):
            return [{"id": "MSN-1"}]

        def search(self, query):
            return [{"sku": "BAT-001", "query": query}]

        def propose(self, mission_id, sku, qty):
            return {"mission_id": mission_id, "sku": sku, "qty": qty}

        def place(self, approval_id):
            return {"approval_id": approval_id}

        def orders(self):
            return []

    fake_pkg = types.ModuleType("langchain_core")
    fake_tools = types.ModuleType("langchain_core.tools")
    fake_tools.tool = lambda fn: fn
    monkeypatch.setitem(sys.modules, "langchain_core", fake_pkg)
    monkeypatch.setitem(sys.modules, "langchain_core.tools", fake_tools)

    wrapped = tools(FakeClient(), "langchain")
    assert [fn.__name__ for fn in wrapped] == ["missions", "search", "propose", "place", "orders"]
    assert json.loads(wrapped[0]()) == [{"id": "MSN-1"}]


def test_pyproject_declares_framework_extras_with_empty_base_deps():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = data["project"]
    assert project["dependencies"] == []

    extras = project["optional-dependencies"]
    expected = {
        "langchain": "langchain-core",
        "crewai": "crewai",
        "openai-agents": "openai-agents",
        "mcp-client": "mcp",
        "otel": "opentelemetry-api",
    }
    assert set(extras) == set(expected)
    for extra, pkg in expected.items():
        specs = extras[extra]
        assert len(specs) == 1
        assert specs[0].startswith(f"{pkg}>=")
        assert ",<" in specs[0]
