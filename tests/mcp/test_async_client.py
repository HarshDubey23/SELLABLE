import asyncio
import json
from pathlib import Path

import pytest

from examples.merchant_check import AGENT, review, service
from mcp_server.client import AsyncClient


@pytest.mark.parametrize("url", [
    "https://127.0.0.1:8795/mcp",
    "http://localhost:8795/mcp",
    "http://127.0.0.1:8795/other",
    "http://user@127.0.0.1:8795/mcp",
])
def test_async_client_rejects_non_private_endpoints(url):
    with pytest.raises(ValueError):
        AsyncClient("token", url)


@pytest.mark.parametrize("token", ["", "token\r\nInjected: yes", "token\n", "é"])
def test_async_client_rejects_invalid_tokens(token):
    with pytest.raises(ValueError):
        AsyncClient(token)


def test_async_basket_and_tool_helpers(tmp_path):
    catalog = Path(__file__).resolve().parents[2] / "examples" / "shop.csv"
    with service(str(tmp_path), "csv", str(catalog)) as (url, sync_client):
        async def run():
            client = AsyncClient(AGENT, url + "/mcp")
            mid = (await client.missions())[0]["mission_id"]
            assert await client.get_product("PAD-21") == sync_client.get_product("PAD-21")
            assert await client.list_categories() == sync_client.list_categories()
            assert await client.get_policy() == sync_client.get_policy()
            items = [{"sku": "PAD-21", "qty": 2}, {"sku": "INK-11", "qty": 1}]
            with pytest.raises(TypeError):
                await client.propose(mid, "PAD-21", 1, items=items)
            assert (await client.propose(mid, items=[]))["rule_id"] == "INVALID_BASKET"
            proposal = await client.propose(mid, items=items)
            assert proposal["decision"] == "PENDING"
            aid = proposal["approval_id"]
            assert [r["id"] for r in review(url)["reviews"]] == [aid]
            assert (await client.place(aid))["status"] == "REFUSED"
            review(url, aid)
            order = await client.place(aid)
            assert order["amount_paise"] == 64000
            assert await client.get_order(order["order_id"]) == sync_client.get_order(order["order_id"])

        asyncio.run(run())


def test_async_client_against_merchant(tmp_path):
    catalog = Path(__file__).resolve().parents[2] / "examples" / "shop.csv"
    with service(str(tmp_path), "csv", str(catalog)) as (url, sync_client):
        async def run():
            client = AsyncClient(AGENT, url + "/mcp")
            missions, results = await asyncio.gather(client.missions(), client.search("notebook"))
            # The two calls can straddle a minute boundary, so expires_in_minutes may differ by one.
            expected = sync_client.missions()
            for got, want in zip(missions, expected, strict=True):
                assert abs(got.pop("expires_in_minutes") - want.pop("expires_in_minutes")) <= 1
            assert missions == expected
            assert results == sync_client.search("notebook")
            assert (await client.search_page("notebook"))["results"] == results
            mission = missions[0]["mission_id"]
            assert (await client.propose(mission, "USB-32", 1))["rule_id"] == "R2_FORBIDDEN"
            proposal = await client.propose(mission, "PAD-21", 1)
            assert proposal["decision"] == "PENDING"
            approval = proposal["approval_id"]
            assert (await client.place(approval))["status"] == "REFUSED"
            review(url, approval, "APPROVED")
            assert (await client.place(approval))["status"] == "PAID"
            assert len(await client.orders()) == 1
            assert (await client.audit())["ok"]

        asyncio.run(run())


@pytest.mark.parametrize(("tool", "args", "message"), [
    ("get_order", {"order_id": "nope"}, "unknown order nope"),
    ("missing_tool", {}, "unknown tool: missing_tool"),
])
def test_clients_preserve_merchant_errors(tmp_path, tool, args, message):
    catalog = Path(__file__).resolve().parents[2] / "examples" / "shop.csv"
    with service(str(tmp_path), "csv", str(catalog)) as (url, sync_client):
        with pytest.raises(RuntimeError, match=message):
            sync_client.call(tool, **args)
        with pytest.raises(RuntimeError, match=message):
            asyncio.run(AsyncClient(AGENT, url + "/mcp").call(tool, **args))


def test_concurrent_requests_overlap_and_initialize_once():
    async def run():
        active = 0
        both_started = asyncio.Event()
        methods = []

        async def handler(reader, writer):
            nonlocal active
            try:
                headers = await reader.readuntil(b"\r\n\r\n")
                length = next(int(line.split(b":", 1)[1]) for line in headers.split(b"\r\n")
                              if line.lower().startswith(b"content-length:"))
                request = json.loads(await reader.readexactly(length))
                methods.append(request["method"])
                if request["method"] == "tools/call":
                    active += 1
                    if active == 2:
                        both_started.set()
                    await asyncio.wait_for(both_started.wait(), 2)
                    active -= 1
                result = {"structuredContent": {"results": ["ok"]}}
                body = (json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}).encode()
                        if "id" in request else b"")
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(body)).encode()
                             + b"\r\n\r\n" + body)
                await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()

        server = await asyncio.start_server(handler, "127.0.0.1", 0)
        async with server:
            port = server.sockets[0].getsockname()[1]
            client = AsyncClient("token", f"http://127.0.0.1:{port}/mcp")
            assert await asyncio.gather(client.search("one"), client.search("two")) == [["ok"], ["ok"]]
            assert methods.count("initialize") == 1
            assert methods.count("notifications/initialized") == 1
            assert methods.count("tools/call") == 2

    asyncio.run(run())


@pytest.mark.parametrize(("response", "message"), [
    ({"id": 999, "result": {}}, "Merchant request failed"),
    ({"id": 999, "error": {"message": "unrelated error"}}, "Merchant request failed"),
    ({"id": 1, "error": {"code": -1}}, "Merchant request failed"),
    ({"id": 1, "error": {"message": "  "}}, "Merchant request failed"),
    ({"id": 1, "result": {"isError": True}}, "Merchant request failed"),
    ({"id": 1, "result": {"isError": True, "content": [
        {"type": "text", "text": "tool error: unavailable"}]}}, "tool error: unavailable"),
])
def test_json_rpc_errors_are_rejected(response, message):
    async def run():
        client = AsyncClient("token")
        reader = asyncio.StreamReader()
        body = json.dumps({"jsonrpc": "2.0", **response}).encode()
        reader.feed_data(b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(body)).encode()
                         + b"\r\n\r\n" + body)
        reader.feed_eof()
        with pytest.raises(RuntimeError, match=message):
            await client._response(reader, 1, False)

    asyncio.run(run())
