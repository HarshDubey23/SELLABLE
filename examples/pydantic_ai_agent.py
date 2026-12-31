"""Use SELLABLE from a Pydantic AI agent.

The script connects Pydantic AI's MCPToolset to this checkout's stdio server and
lets an Agent shop inside a mission you signed. This file defines no tools of its
own: the model only sees the server's SKU/quantity tools, amounts and payee come
from the server, and every purchase passes the policy gateway first. The gateway's
decisions are printed next to the agent's reply, so you need not trust its summary.

Pydantic AI is optional. Without it the script prints an install hint and exits:

    pip install "pydantic-ai-slim[mcp,openai]>=2"
    python -m mcp_server.server mission new --budget 2000 --category books --forbid electronics
    export OPENAI_API_KEY=...                     # the provider's key
    export OPENAI_BASE_URL=https://api.groq.com/openai/v1   # optional
    export MODEL=openai/gpt-oss-20b                         # optional
    python examples/pydantic_ai_agent.py "Buy me two novels"

Run from a clone. It speaks the same stdio JSON-RPC server as `examples/llamaindex_agent.py`.
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
INSTALL_HINT = (
    "Pydantic AI is optional and is not installed. Install it with:\n"
    '  pip install "pydantic-ai-slim[mcp,openai]>=2"'
)
# Same boundary the other examples check: nothing the model fills in may be money.
_AMOUNT_OR_PAYEE = frozenset({"amount", "amount_inr", "payee", "price"})
_INSTRUCTIONS = (
    "Shop inside a signed mission. Call list_missions, search the catalog, "
    "then propose_purchase with sku and qty only. On APPROVE, call place_order "
    "with the approval_id. You cannot set prices, payees or budgets."
)


def load_framework() -> tuple[Any, Any, Any] | None:
    """Import the agent, MCP toolset and stdio transport, or None without Pydantic AI."""
    try:
        from pydantic_ai import Agent
        from pydantic_ai.mcp import MCPToolset, StdioTransport
    except ImportError:
        return None
    return Agent, MCPToolset, StdioTransport


def server_env() -> dict[str, str]:
    """The server's own settings and this checkout's path. The model key stays here."""
    env = {k: v for k, v in os.environ.items() if k.startswith("SELLABLE_")}
    return {**env, "PYTHONPATH": str(REPO)}


def amount_or_payee_fields(tools: list[Any]) -> list[str]:
    """Tools whose input schema lets the model state an amount or a payee."""
    found: list[str] = []
    for tool in tools:
        # The MCP SDK renamed inputSchema in v2. Pydantic AI 2 runs on either version.
        schema = getattr(tool, "input_schema", None) or tool.inputSchema
        hit = _AMOUNT_OR_PAYEE & set(schema.get("properties") or {})
        if hit:
            found.append(f"{tool.name}: {', '.join(sorted(hit))}")
    return found


def gateway_decisions(messages: list[Any]) -> list[str]:
    """What the server answered to each proposal and order, read from its own results."""
    lines: list[str] = []
    for part in (p for m in messages for p in m.parts if p.part_kind == "tool-return"):
        if part.tool_name in ("propose_purchase", "place_order") and isinstance(part.content, dict):
            verdict = part.content.get("decision") or part.content.get("status")
            reason = part.content.get("reason")
            lines.append(f"[gateway] {part.tool_name}: {verdict}" + (f" ({reason})" if reason else ""))
    return lines


def chat_model() -> Any:
    """An OpenAI-compatible chat model. `MODEL` may be `gpt-4o-mini` or `openai:...`."""
    from pydantic_ai.models.openai import OpenAIChatModel
    return OpenAIChatModel(os.environ.get("MODEL", "gpt-4o-mini").removeprefix("openai:"))


async def run_agent(task: str, *, model: Any = None) -> str:
    """One shopping task. `model` is injectable so a test can script the tool calls."""
    loaded = load_framework()
    if loaded is None:
        raise RuntimeError(INSTALL_HINT)
    agent_cls, toolset_cls, transport_cls = loaded
    toolset = toolset_cls(transport_cls(sys.executable, ["-m", "mcp_server.server"],
                                        env=server_env(), keep_alive=False))
    async with toolset:
        bad = amount_or_payee_fields(await toolset.list_tools())
        if bad:
            raise RuntimeError("refusing tools that take an amount or payee: " + "; ".join(bad))
        agent = agent_cls(model or chat_model(), toolsets=[toolset], instructions=_INSTRUCTIONS)
        result = await agent.run(task)
    return "\n".join([*gateway_decisions(result.all_messages()), result.output])


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    if load_framework() is None:
        print(INSTALL_HINT, file=sys.stderr)
        return 2
    if not os.environ.get("OPENAI_API_KEY"):
        print("Set OPENAI_API_KEY (and optionally OPENAI_BASE_URL and MODEL).", file=sys.stderr)
        return 2
    try:
        print(asyncio.run(run_agent(" ".join(sys.argv[1:]))))
    except ImportError:
        print(INSTALL_HINT, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
