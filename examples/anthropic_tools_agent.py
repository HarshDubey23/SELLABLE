"""Use SELLABLE from an agent loop on the Anthropic Messages API.

The script starts the SELLABLE MCP server over stdio, passes its tools to the
model as client tools, and lets the model shop inside a mission you signed.
The model only ever sees SKU/quantity tools: amounts and payee come from the
server, and every purchase passes the R1-R12 gateway first.

The official `anthropic` SDK is optional for SELLABLE; the script prints an
install hint when it is missing:

    pip install anthropic
    sellable-mcp mission new --budget 2000 --category books --forbid electronics
    ant auth login            # or: export ANTHROPIC_API_KEY=...
    export ANTHROPIC_MODEL=claude-opus-5-5   # optional, this is the default
    python examples/anthropic_tools_agent.py "Buy me two novels"

Run from a clone (it adds the repo to the path) or after `pip install "git+https://github.com/HarshDubey23/SELLABLE"`.
"""
from __future__ import annotations

import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from openai_tools_agent import McpStdio  # noqa: E402  (same stdio MCP client, no SDK needed)

DEFAULT_MODEL = "claude-opus-5-5"
# create(system, messages, tools) -> a Messages API response (or anything with the same attributes)
Create = Callable[[str, list[dict[str, Any]], list[dict[str, Any]]], Any]


def anthropic_tools(mcp_tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """MCP tool definitions -> Messages API client tools (the schemas are already JSON Schema)."""
    return [{"name": t["name"], "description": t.get("description", ""),
             "input_schema": t.get("inputSchema") or {"type": "object", "properties": {}}}
            for t in mcp_tools]


def sdk_create(model: str) -> Create:
    """Messages API calls through the official SDK.

    Credentials come from the environment (ANTHROPIC_API_KEY, or an `ant auth login`
    profile). A policy refusal falls back to another model server-side.
    """
    import anthropic

    client = anthropic.Anthropic()

    def create(system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Any:
        return client.beta.messages.create(
            model=model, max_tokens=16000, system=system, tools=tools, messages=messages,
            output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default")
    return create


def _text(content: list[Any]) -> str:
    return "\n".join(b.text for b in content if getattr(b, "type", None) == "text").strip()


def run_agent(task: str, mcp: McpStdio, create: Create, max_turns: int = 10) -> str:
    """Manual tool-use loop. Tool errors and gateway refusals go back to the model as tool results."""
    tools = anthropic_tools(mcp.tools())
    messages: list[dict[str, Any]] = [{"role": "user", "content": task}]
    for _ in range(max_turns):
        response = create(mcp.instructions, messages, tools)
        # keep the whole content (thinking and tool_use blocks too), never just the text
        messages.append({"role": "assistant", "content": response.content})
        if response.stop_reason == "refusal":
            return "stopped: the model declined this request"
        if response.stop_reason == "pause_turn":
            continue
        if response.stop_reason != "tool_use":
            return _text(response.content)
        results = []
        for block in response.content:
            if getattr(block, "type", None) != "tool_use":
                continue
            try:
                out, failed = mcp.call(block.name, dict(block.input)), False
            except RuntimeError as exc:
                out, failed = f"error: {exc}", True
            print(f"  -> {block.name}({block.input})", file=sys.stderr)
            results.append({"type": "tool_result", "tool_use_id": block.id,
                            "content": out, **({"is_error": True} if failed else {})})
        # every result for this turn goes back in one user message
        messages.append({"role": "user", "content": results})
    return "stopped: turn limit reached"


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    try:
        create = sdk_create(os.environ.get("ANTHROPIC_MODEL", DEFAULT_MODEL))
    except ImportError:
        print("This example needs the Anthropic SDK: pip install anthropic", file=sys.stderr)
        return 2
    mcp = McpStdio()
    try:
        print(run_agent(" ".join(sys.argv[1:]), mcp, create))
    finally:
        mcp.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
