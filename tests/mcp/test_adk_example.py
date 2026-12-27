"""Exercise the real ADK stdio adapter with no model or API key."""

import asyncio
import subprocess
import sys
from pathlib import Path

import pytest


def test_adk_shopping_tools(tmp_path, monkeypatch):
    pytest.importorskip("google.adk")
    pytest.importorskip("mcp")
    from examples.adk_agent import shopping_tools

    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    subprocess.run(
        [sys.executable, "-m", "mcp_server.server", "mission", "new",
         "--budget", "2000", "--category", "books", "--forbid", "electronics"],
        cwd=Path(__file__).resolve().parents[2], check=True,
    )

    async def exercise():
        toolset = shopping_tools()
        try:
            tools = {tool.name: tool for tool in await toolset.get_tools()}
            assert set(tools) == {
                "list_missions", "search_catalog", "propose_purchase", "place_order",
            }

            async def call(name, **args):
                result = await tools[name].run_async(args=args, tool_context=None)
                return result["structuredContent"]

            mission, = (await call("list_missions"))["missions"]
            catalog = await call("search_catalog", category="books", max_results=25)
            book = min(catalog["results"], key=lambda item: item["price_paise"])
            decision = await call("propose_purchase", mission_id=mission["mission_id"],
                                  items=[{"sku": book["sku"], "qty": 1}])
            assert decision["decision"] == "APPROVE" and decision["approval_id"]

            electronics = await call("search_catalog", category="electronics")
            refused = await call("propose_purchase", mission_id=mission["mission_id"],
                                 items=[{"sku": electronics["results"][0]["sku"], "qty": 1}])
            assert refused["decision"] == "REJECT" and "approval_id" not in refused
        finally:
            await toolset.close()

    asyncio.run(exercise())
