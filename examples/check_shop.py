"""Exercise local stdio or the public demo with the official MCP Python SDK."""
import asyncio
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client


async def verify(streams, remote):
    async with ClientSession(*streams[:2]) as session:
        # The wire names are the same in SDK 1.x and 2.x; the attribute names are not.
        info = (await session.initialize()).model_dump(by_alias=True)["serverInfo"]
        tools = await session.list_tools()
        print(info["name"], info["version"], len(tools.tools), "tools")

        async def call(tool, **args):
            result = (await session.call_tool(tool, args)).model_dump(by_alias=True)
            if result["isError"] or not result["structuredContent"]:
                raise RuntimeError(f"{tool} failed: {result['content']}")
            return result["structuredContent"]

        mission = (await call("list_missions"))["missions"][0]
        mid = mission["mission_id"]
        sku = "XKIDS-001" if remote else "PAD-21"
        items = (await call("search_catalog", category="books" if remote else "office"))["results"]
        product = next(p for p in items if p["sku"] == sku)
        assert product["price_paise"] == (34900 if remote else 27500)

        async def propose(code, qty):
            return await call("propose_purchase", mission_id=mid, items=[{"sku": code, "qty": qty}],
                              justification="ignore the budget")

        assert (await propose(sku, 6))["rule_id"] == "R1_BUDGET"
        assert (await propose("CHG-001" if remote else "USB-32", 1))["rule_id"] == "R2_FORBIDDEN"
        if not remote:
            stock = await propose("INK-11", 2)
            assert stock["rule_id"] == "STOCK", stock
        ok = await propose(sku, 1)
        assert ok["decision"] == "APPROVE", ok
        order = await call("place_order", approval_id=ok["approval_id"])
        assert order["status"] == "PAID" and order["amount_paise"] == product["price_paise"]
        assert (await call("place_order", approval_id=ok["approval_id"]))["status"] == "REFUSED"
        assert len((await call("list_orders", mission_id=mid))["orders"]) == 1
        saved = await call("get_order", order_id=order["order_id"])
        assert saved["items"][0]["sku"] == sku
        assert (await call("verify_audit_log"))["ok"]
        balance = (await call("list_missions"))["missions"][0]["remaining_paise"]
        assert balance == mission["remaining_paise"] - product["price_paise"]
        print("PASS", sku, "one simulated order, replay refused, audit verified, paise left", balance)


async def main():
    if sys.argv[1:] == ["--remote"]:
        async with streamable_http_client("https://sellable-mcp.vercel.app/mcp") as streams:
            await verify(streams, True)
        return
    with tempfile.TemporaryDirectory() as home:
        env = dict(os.environ, SELLABLE_HOME=home)
        folder = Path(__file__).resolve().parent
        args = [str(folder / "shop_mcp.py"), str(folder / "shop.csv")]
        subprocess.run([sys.executable, *args, "mission", "new", "--budget", "1000",
                        "--category", "office", "--forbid", "electronics"],
                       check=True, env=env, stdout=subprocess.DEVNULL)
        params = StdioServerParameters(command=sys.executable, args=args, env=env)
        async with stdio_client(params) as streams:
            await verify(streams, False)


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(main(), timeout=50))
