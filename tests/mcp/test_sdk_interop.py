"""Interop: the official MCP Python SDK client talks to SELLABLE over stdio and Streamable HTTP.

The other MCP tests send hand-written JSON-RPC. These use the reference client instead, so a
framing, capability or content-shape mistake that real clients would hit shows up here too.
Skipped when the `mcp` package is not installed (it is pinned in sdk/frameworks.txt).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("mcp")
import anyio  # noqa: E402  (installed with mcp)
from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

try:  # renamed in newer SDK releases; keep both so the pin can move
    from mcp.client.streamable_http import streamable_http_client  # noqa: E402
except ImportError:  # pragma: no cover
    from mcp.client.streamable_http import streamablehttp_client as streamable_http_client

from tests.mcp.test_http_transport import Server  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
EXPECTED_TOOLS = {"search_catalog", "get_product", "list_categories", "list_missions",
                  "propose_purchase", "place_order", "get_order", "list_orders", "get_policy",
                  "verify_audit_log"}
BOOK = "XALGO-001"  # ₹549 book, inside a ₹2,000 books mission


def _data(result) -> dict:
    assert not result.isError, result.content
    if result.structuredContent is not None:
        return result.structuredContent
    return json.loads(result.content[0].text)


async def _shop(session: ClientSession) -> None:
    init = await session.initialize()
    assert init.serverInfo.name == "sellable"
    names = {t.name for t in (await session.list_tools()).tools}
    assert names == EXPECTED_TOOLS

    missions = _data(await session.call_tool("list_missions", {}))["missions"]
    assert len(missions) == 1
    mission_id = missions[0]["mission_id"]

    verdict = _data(await session.call_tool(
        "propose_purchase", {"mission_id": mission_id, "items": [{"sku": BOOK, "qty": 1}]}))
    assert verdict["decision"] == "APPROVE", verdict

    order = _data(await session.call_tool("place_order", {"approval_id": verdict["approval_id"]}))
    assert order["status"] == "PAID", order

    # A refusal is a normal tool result for the model to read, not a protocol error.
    replay = _data(await session.call_tool("place_order", {"approval_id": verdict["approval_id"]}))
    assert replay["status"] == "REFUSED", replay

    audit = _data(await session.call_tool("verify_audit_log", {}))
    assert audit["ok"] is True and audit["entries"] >= 3, audit


def test_stdio_purchase_with_the_reference_client(tmp_path):
    env = {**os.environ, "SELLABLE_HOME": str(tmp_path), "PYTHONPATH": str(ROOT)}
    signed = subprocess.run([sys.executable, "-m", "mcp_server.server", "mission", "new",
                             "--budget", "2000", "--category", "books", "--hours", "1"],
                            cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8")
    assert signed.returncode == 0, signed.stderr
    params = StdioServerParameters(command=sys.executable, args=["-m", "mcp_server.server"],
                                   env=env, cwd=str(ROOT))

    async def run():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await _shop(session)

    anyio.run(run)


def test_streamable_http_purchase_with_the_reference_client(tmp_path):
    server = Server(tmp_path, "--sandbox")
    try:
        async def run():
            async with streamable_http_client(server.base + "/mcp") as (read, write, _):
                async with ClientSession(read, write) as session:
                    await _shop(session)

        anyio.run(run)
    finally:
        server.close()
