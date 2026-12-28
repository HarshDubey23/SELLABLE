"""Offline end-to-end acceptance test. Run from the repository with the package installed."""
import argparse
import asyncio
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from mcp_server.client import Client

ROOT = Path(__file__).resolve().parents[1]
AGENT, HUMAN = secrets.token_hex(32), secrets.token_hex(32)


@contextmanager
def service(home, source, location):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen([sys.executable, "-m", "mcp_server.merchant", source, location,
                             "--port", str(port), "--data", home, "--budget", "1000",
                             "--allow", "office", "--forbid", "electronics"],
                            cwd=ROOT, env=dict(os.environ, SELLABLE_AGENT_TOKEN=AGENT, SELLABLE_REVIEW_TOKEN=HUMAN))
    try:
        for _ in range(600):
            if proc.poll() is not None:
                raise RuntimeError("merchant exited")
            try:
                with urlopen(url, timeout=2) as r:
                    assert b"Review purchases" in r.read()
                break
            except OSError:
                time.sleep(.2)
        else:
            raise TimeoutError("merchant startup")
        yield url, Client(AGENT, url + "/mcp")
    finally:
        proc.terminate()
        proc.wait(timeout=15)


def review(url, aid=None, decision="APPROVED", token=HUMAN):
    path = "/decide" if aid else "/reviews"
    data = json.dumps({"id": aid, "decision": decision}).encode()
    req = Request(url + path, data, {"Content-Type": "application/json", "Authorization": "Bearer " + token})
    with urlopen(req, timeout=10) as response:
        return json.load(response)


async def frameworks(client, url):
    from agents.tool_context import ToolContext

    from mcp_server.frameworks import tools

    for name in ("langchain", "crewai", "openai"):
        functions = tools(client, name)
        args = {"query": "notebook"}
        if name == "langchain":
            result = functions[1].invoke(args)
        elif name == "crewai":
            result = functions[1].run(**args)
        else:
            context = ToolContext(context=None, tool_name="search", tool_call_id="call_test",
                                  tool_arguments=json.dumps(args))
            result = await functions[1].on_invoke_tool(context, json.dumps(args))
        assert json.loads(result)[0]["sku"] == "PAD-21"
        print("PASS", name, "native tool invocation")

    import httpx
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    async with httpx.AsyncClient(headers={"Authorization": "Bearer " + AGENT}) as http:
        async with streamable_http_client(url + "/mcp", http_client=http, terminate_on_close=False) as streams:
            async with ClientSession(*streams[:2]) as session:
                await session.initialize()
                # The wire names are the same in SDK 1.x and 2.x; the attribute names are not.
                result = (await session.call_tool("list_missions", {})).model_dump(by_alias=True)
                assert result["structuredContent"]["missions"][0]["remaining_paise"] == 100000
                print("PASS official MCP client")


def check_basket(url, aid):
    pending = [r for r in review(url)["reviews"] if r["state"] == "PENDING"]
    assert [r["id"] for r in pending] == [aid]
    assert [(i["sku"], i["qty"]) for i in pending[0]["items"]] == [("PAD-21", 2), ("INK-11", 1)]
    assert pending[0]["amount"] == 64000
    assert review(url, aid, "DENIED")["state"] == "DENIED"


def run(args):
    with tempfile.TemporaryDirectory() as home:
        with service(home, args.source, args.location) as (url, client):
            if args.frameworks:
                asyncio.run(frameworks(client, url))
            if args.typescript:
                env = dict(os.environ, MERCHANT_URL=url + "/mcp", SELLABLE_AGENT_TOKEN=AGENT)
                aid = subprocess.check_output(["node", "sdk/typescript/check.mjs"], cwd=ROOT,
                                              text=True, env=env).strip()
                check_basket(url, aid)
                assert client.place(aid)["status"] == "REFUSED"
                print("PASS TypeScript and denial")
            mid = client.missions()[0]["mission_id"]
            assert client.get_product("PAD-21")["price_paise"] == 27500
            assert client.list_categories()["office"] >= 1
            assert client.get_policy()["rules"]
            if args.source == "csv" and not args.browser:
                basket = client.propose(mid, items=[{"sku": "PAD-21", "qty": 2}, {"sku": "INK-11", "qty": 1}])
                assert basket["decision"] == "PENDING"
                check_basket(url, basket["approval_id"])
            assert client.search("notebook")[0]["price_paise"] == 27500
            assert client.propose(mid, "USB-32", 1)["rule_id"] == "R2_FORBIDDEN"
            assert client.propose(mid, "PAD-21", 6)["rule_id"] == "R1_BUDGET"
            p = client.propose(mid, "PAD-21", 1)
            assert p["decision"] == "PENDING"
            aid = p["approval_id"]
            assert client.place(aid)["status"] == "REFUSED"
            try:
                review(url, aid, token=AGENT)
            except HTTPError as exc:
                assert exc.code == 401
            else:
                raise AssertionError("an agent could approve its own order")
            if args.browser:
                subprocess.run(["node", args.browser], check=True, env=dict(
                    os.environ, REVIEW_URL=url, SELLABLE_REVIEW_TOKEN=HUMAN))
            else:
                assert review(url, aid)["state"] == "APPROVED"
            with ThreadPoolExecutor(2) as pool:
                statuses = sorted(x["status"] for x in pool.map(client.place, [aid, aid]))
            assert statuses == ["PAID", "REFUSED"]
            assert client.audit()["ok"]
            print("PASS human gate and concurrent replay refusal")
        with service(home, args.source, args.location) as (url, client):
            assert client.missions()[0]["remaining_paise"] == 72500
            orders = client.orders()
            assert len(orders) == 1 and client.place(aid)["status"] == "REFUSED"
            order = orders[0]
            assert client.get_order(order["order_id"]) == order
            assert client.audit()["ok"] and review(url)["reviews"]
            print("PASS persistent order, balance and audit after restart")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--frameworks", action="store_true")
    parser.add_argument("--typescript", action="store_true")
    parser.add_argument("--browser", help="Optional local browser test script")
    parser.add_argument("--source", choices=["csv", "woo", "shopify"], default="csv")
    parser.add_argument("--location", default=str(ROOT / "examples/shop.csv"))
    run(parser.parse_args())
