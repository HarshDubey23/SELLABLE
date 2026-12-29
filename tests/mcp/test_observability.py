"""Opt-in structured logs and OpenTelemetry spans per tool call (#121)."""

from __future__ import annotations

import json
import sys
import types
from contextlib import contextmanager

from mcp_server import server


def _call(name, arguments=None):
    msg = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments or {}},
    }
    return json.loads(server.handle_message(msg))


def _lines(capsys):
    err = capsys.readouterr().err
    return [json.loads(line) for line in err.splitlines() if line.strip()]


def test_no_output_by_default(monkeypatch, capsys):
    monkeypatch.delenv("SELLABLE_LOG_FORMAT", raising=False)
    monkeypatch.delenv("SELLABLE_OTEL", raising=False)
    monkeypatch.setitem(server.TOOL_FUNCS, "fake_tool", lambda: {"decision": "APPROVE"})
    _call("fake_tool")
    assert capsys.readouterr().err == ""


def test_json_log_line_per_call_without_arguments(monkeypatch, capsys):
    monkeypatch.setenv("SELLABLE_LOG_FORMAT", "json")
    monkeypatch.delenv("SELLABLE_OTEL", raising=False)
    monkeypatch.setitem(
        server.TOOL_FUNCS,
        "fake_tool",
        lambda secret=None: {"decision": "REJECT", "rule_id": "R1_BUDGET"},
    )
    _call("fake_tool", {"secret": "s3cr3t-approval-value"})
    err = capsys.readouterr().err
    assert "s3cr3t-approval-value" not in err
    records = [json.loads(line) for line in err.splitlines() if line.strip()]
    assert len(records) == 1
    assert records[0]["tool"] == "fake_tool"
    assert records[0]["decision"] == "REJECT"
    assert records[0]["rule_id"] == "R1_BUDGET"
    assert isinstance(records[0]["ms"], (int, float)) and records[0]["ms"] >= 0


def test_json_log_covers_unknown_and_failing_tools(monkeypatch, capsys):
    monkeypatch.setenv("SELLABLE_LOG_FORMAT", "json")
    monkeypatch.delenv("SELLABLE_OTEL", raising=False)

    def boom():
        raise RuntimeError("kaboom")

    monkeypatch.setitem(server.TOOL_FUNCS, "boom_tool", boom)
    _call("no_such_tool")
    resp = _call("boom_tool")
    assert resp["result"]["isError"] is True
    err = capsys.readouterr().err
    records = [json.loads(line) for line in err.splitlines() if line.lstrip().startswith("{")]
    assert [r["tool"] for r in records] == ["<unknown>", "boom_tool"]
    assert [r["decision"] for r in records] == ["ERROR", "ERROR"]
    assert [r["rule_id"] for r in records] == [None, None]


def test_otel_span_when_package_available(monkeypatch, capsys):
    monkeypatch.delenv("SELLABLE_LOG_FORMAT", raising=False)
    monkeypatch.setenv("SELLABLE_OTEL", "1")
    spans = []

    class FakeSpan:
        def __init__(self):
            self.attributes = {}

        def set_attribute(self, key, value):
            self.attributes[key] = value

    class FakeTracer:
        @contextmanager
        def start_as_current_span(self, name):
            span = FakeSpan()
            spans.append((name, span))
            yield span

    fake = types.ModuleType("opentelemetry")
    fake.trace = types.SimpleNamespace(get_tracer=lambda name: FakeTracer())
    monkeypatch.setitem(sys.modules, "opentelemetry", fake)
    monkeypatch.setitem(
        server.TOOL_FUNCS,
        "fake_tool",
        lambda: {"decision": "REJECT", "rule_id": "R1_BUDGET"},
    )
    _call("fake_tool")
    assert capsys.readouterr().err == ""
    assert len(spans) == 1
    name, span = spans[0]
    assert name == "tool.fake_tool"
    assert span.attributes["tool"] == "fake_tool"
    assert span.attributes["decision"] == "REJECT"
    assert span.attributes["rule_id"] == "R1_BUDGET"
    assert span.attributes["ms"] >= 0


def test_otel_enabled_but_package_missing_is_noop(monkeypatch, capsys):
    monkeypatch.delenv("SELLABLE_LOG_FORMAT", raising=False)
    monkeypatch.setenv("SELLABLE_OTEL", "1")
    monkeypatch.setitem(sys.modules, "opentelemetry", None)
    monkeypatch.setitem(server.TOOL_FUNCS, "fake_tool", lambda: {"decision": "APPROVE"})
    resp = _call("fake_tool")
    assert resp["result"]["structuredContent"]["decision"] == "APPROVE"
    assert capsys.readouterr().err == ""


def test_span_exit_failure_does_not_hide_paid_order(monkeypatch, capsys):
    monkeypatch.delenv("SELLABLE_LOG_FORMAT", raising=False)
    monkeypatch.setenv("SELLABLE_OTEL", "1")

    class FakeSpan:
        def set_attribute(self, key, value):
            pass

    class FakeTracer:
        @contextmanager
        def start_as_current_span(self, name):
            yield FakeSpan()
            raise OSError("span close failed")

    fake = types.ModuleType("opentelemetry")
    fake.trace = types.SimpleNamespace(get_tracer=lambda name: FakeTracer())
    monkeypatch.setitem(sys.modules, "opentelemetry", fake)
    monkeypatch.setitem(
        server.TOOL_FUNCS, "place_order", lambda approval_id: {"status": "PAID"}
    )
    resp = _call("place_order", {"approval_id": "apv_test"})
    assert resp["result"]["structuredContent"] == {"status": "PAID"}
    assert capsys.readouterr().err == ""


def test_unknown_tool_uses_fixed_name_in_log_and_span(monkeypatch, capsys):
    monkeypatch.setenv("SELLABLE_LOG_FORMAT", "json")
    monkeypatch.setenv("SELLABLE_OTEL", "1")
    spans = []

    class FakeSpan:
        def __init__(self):
            self.attributes = {}

        def set_attribute(self, key, value):
            self.attributes[key] = value

    class FakeTracer:
        @contextmanager
        def start_as_current_span(self, name):
            span = FakeSpan()
            spans.append((name, span))
            yield span

    fake = types.ModuleType("opentelemetry")
    fake.trace = types.SimpleNamespace(get_tracer=lambda name: FakeTracer())
    monkeypatch.setitem(sys.modules, "opentelemetry", fake)
    _call("x" * 5000)
    records = _lines(capsys)
    assert [r["tool"] for r in records] == ["<unknown>"]
    assert [name for name, span in spans] == ["tool.<unknown>"]
    assert spans[0][1].attributes["tool"] == "<unknown>"
