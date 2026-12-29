"""Optional observability for MCP tool calls (issue #121).

Two independent, opt-in outputs, both off by default so the stdio
protocol stream and existing behaviour are unchanged:

- ``SELLABLE_LOG_FORMAT=json`` writes one JSON line per ``tools/call``
  to **stderr** (stdout carries the protocol) with only ``tool``,
  ``decision``, ``rule_id`` and ``ms``. Tool arguments are never
  logged, so mission ids, approvals and other secrets cannot leak
  through this path.
- ``SELLABLE_OTEL=1`` wraps each tool call in an OpenTelemetry span
  named ``tool.<name>`` with the same fields as attributes, but only
  when ``opentelemetry`` is importable (install the ``otel`` extra).
  Without the package this is a silent no-op: the base install stays
  standard-library only.

Observability must never break a tool call, so every emit path is
best-effort and swallows its own errors.
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from typing import Any

_TRUTHY = {"1", "true", "yes", "on"}


def _json_logs_enabled() -> bool:
    return os.environ.get("SELLABLE_LOG_FORMAT", "").strip().lower() == "json"


def _otel_enabled() -> bool:
    return os.environ.get("SELLABLE_OTEL", "").strip().lower() in _TRUTHY


def _tracer() -> Any | None:
    """Return an OpenTelemetry tracer, or None when unavailable."""
    try:
        from opentelemetry import trace
    except Exception:  # not installed: optional dependency, stay silent
        return None
    try:
        return trace.get_tracer("sellable.mcp")
    except Exception:
        return None


@contextmanager
def observe_tool_call(tool: str) -> Iterator[dict[str, Any]]:
    """Time one tool call and emit the opt-in log line / span.

    Yields a record the caller fills with ``decision`` and ``rule_id``
    (both default to ``ERROR`` / ``None`` so a call that raises or is
    rejected before dispatch is still reported exactly once).
    """
    record: dict[str, Any] = {"decision": "ERROR", "rule_id": None}
    if not _json_logs_enabled() and not _otel_enabled():
        yield record
        return
    start = time.perf_counter()
    span: Any = None
    stack = ExitStack()
    try:
        if _otel_enabled():
            tracer = _tracer()
            if tracer is not None:
                try:
                    span = stack.enter_context(
                        tracer.start_as_current_span(f"tool.{tool}")
                    )
                except Exception:
                    span = None
        try:
            yield record
        finally:
            ms = round((time.perf_counter() - start) * 1000, 3)
            decision = record.get("decision") or "ERROR"
            rule_id = record.get("rule_id")
            if span is not None:
                try:
                    span.set_attribute("tool", tool)
                    span.set_attribute("decision", decision)
                    if rule_id is not None:
                        span.set_attribute("rule_id", rule_id)
                    span.set_attribute("ms", ms)
                except Exception:
                    pass
            if _json_logs_enabled():
                try:
                    line = json.dumps(
                        {
                            "tool": tool,
                            "decision": decision,
                            "rule_id": rule_id,
                            "ms": ms,
                        }
                    )
                    print(line, file=sys.stderr, flush=True)
                except Exception:
                    pass
    finally:
        # A span that fails to close must not replace the tool result.
        try:
            stack.close()
        except Exception:
            pass
