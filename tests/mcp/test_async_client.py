import asyncio
import json
import socket
import struct
import threading
from contextlib import contextmanager
from pathlib import Path
from urllib.error import URLError

import pytest

from examples.merchant_check import AGENT, review, service
from mcp_server.client import AsyncClient, Client, _validate_endpoint


@pytest.mark.parametrize("client_cls", [Client, AsyncClient])
@pytest.mark.parametrize("url", [
    "https://127.0.0.1:8795/mcp",
    "http://localhost:8795/mcp",
    "http://127.0.0.1:8795/other",
    "http://user@127.0.0.1:8795/mcp",
    "http://:pw@127.0.0.1:8795/mcp",
    "http://127.0.0.1:8795/mcp?a=1",
    "http://127.0.0.1:8795/mcp#x",
])
def test_clients_reject_non_private_endpoints(client_cls, url):
    with pytest.raises(ValueError) as exc_info:
        client_cls("s3cret-token", url)
    assert str(exc_info.value) == "Provide a private loopback merchant endpoint and an agent token"


@pytest.mark.parametrize("port", [8795, 9000])
def test_the_plain_endpoint_is_accepted_on_any_port(port):
    assert _validate_endpoint("s3cret-token", f"http://127.0.0.1:{port}/mcp").port == port


@pytest.mark.parametrize("client_cls", [Client, AsyncClient])
@pytest.mark.parametrize("token", [
    "",
    "secret\r\nInjected: yes",
    "secret\nline2",
    "é",
    "secret₹token",
    "secret\x7ftoken",
])
def test_clients_reject_invalid_tokens_without_leaking(client_cls, token):
    with pytest.raises(ValueError, match="Provide a private loopback merchant endpoint and an agent token") as exc_info:
        client_cls(token, "http://127.0.0.1:1/mcp")
    if token:
        assert token not in str(exc_info.value)
        assert "secret" not in str(exc_info.value)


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


@pytest.mark.parametrize("client_cls", [Client, AsyncClient])
def test_a_lost_approval_is_found_and_placed_once(tmp_path, client_cls):
    catalog = Path(__file__).resolve().parents[2] / "examples" / "shop.csv"
    with service(str(tmp_path), "csv", str(catalog)) as (url, _):
        client = client_cls(AGENT, url + "/mcp")

        def call(name, *args, **kwargs):
            result = getattr(client, name)(*args, **kwargs)
            return asyncio.run(result) if client_cls is AsyncClient else result

        mission = call("missions")[0]["mission_id"]
        assert call("approvals", mission) == []
        items = [{"sku": "PAD-21", "qty": 2}, {"sku": "INK-11", "qty": 1}]
        call("propose", mission, items=items)  # the reply is lost

        found, = call("approvals", mission)
        approval = found["approval_id"]
        assert found["decision"] == "PENDING"
        assert found["items"] == items
        assert found["amount_paise"] == 64000
        assert call("place", approval)["status"] == "REFUSED"  # listing it does not approve it

        review(url, approval)
        found, = call("approvals", mission)
        assert (found["approval_id"], found["decision"]) == (approval, "APPROVE")
        assert call("place", found["approval_id"])["status"] == "PAID"
        assert call("approvals", mission) == []
        assert call("place", approval)["status"] == "REFUSED"
        assert len(call("orders", mission)) == 1

        with pytest.raises(RuntimeError, match="^unknown mission m_nope$"):
            call("approvals", "m_nope")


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
    ("list_orders", {"mission_id": "m_nope"}, "unknown mission m_nope"),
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


def test_clients_raise_same_runtime_error_on_wrong_token(tmp_path):
    catalog = Path(__file__).resolve().parents[2] / "examples" / "shop.csv"
    bad_token = "wrong-agent-token-xyz"
    with service(str(tmp_path), "csv", str(catalog)) as (url, _):
        endpoint = url + "/mcp"
        with pytest.raises(RuntimeError, match="^Merchant returned HTTP 401$") as sync_exc:
            Client(bad_token, endpoint)
        assert bad_token not in str(sync_exc.value)

        with pytest.raises(RuntimeError, match="^Merchant returned HTTP 401$") as async_exc:
            asyncio.run(AsyncClient(bad_token, endpoint).missions())
        assert bad_token not in str(async_exc.value)
def test_search_options_and_orders_by_mission(tmp_path):
    catalog = Path(__file__).resolve().parents[2] / "examples" / "shop.csv"
    with service(str(tmp_path), "csv", str(catalog)) as (url, sync_client):
        assert {p["sku"] for p in sync_client.search(category="office")} == {"PAD-21", "INK-11"}
        assert {p["sku"] for p in sync_client.search("", max_price_inr=300)} == {"PAD-21", "INK-11"}
        assert len(sync_client.search("", max_results=1)) == 1
        assert sync_client.search("notebook", None) == sync_client.search("notebook")
        assert sync_client.search(category="no such category") == []

        mission = sync_client.missions()[0]["mission_id"]
        approval = sync_client.propose(mission, "PAD-21", 1)["approval_id"]
        review(url, approval)
        order = sync_client.place(approval)
        assert [o["order_id"] for o in sync_client.orders(mission)] == [order["order_id"]]
        assert [o["order_id"] for o in sync_client.orders(f" {mission} ")] == [order["order_id"]]
        with pytest.raises(RuntimeError, match="^unknown mission M-UNKNOWN$"):
            sync_client.orders("M-UNKNOWN")
        assert sync_client.orders() == sync_client.orders(mission)

        async def run():
            client = AsyncClient(AGENT, url + "/mcp")
            assert {p["sku"] for p in await client.search(category="office")} == {"PAD-21", "INK-11"}
            assert {p["sku"] for p in await client.search("", max_price_inr=300)} == {"PAD-21", "INK-11"}
            assert len((await client.search_page("", max_results=1))["results"]) == 1
            assert [o["order_id"] for o in await client.orders(mission)] == [order["order_id"]]
            assert [o["order_id"] for o in await client.orders(f" {mission} ")] == [order["order_id"]]
            with pytest.raises(RuntimeError, match="^unknown mission M-UNKNOWN$"):
                await client.orders("M-UNKNOWN")

        asyncio.run(run())


def test_search_and_orders_leave_out_arguments_that_were_not_passed():
    async def run():
        seen = []

        async def handler(reader, writer):
            try:
                headers = await reader.readuntil(b"\r\n\r\n")
                length = next(int(line.split(b":", 1)[1]) for line in headers.split(b"\r\n")
                              if line.lower().startswith(b"content-length:"))
                request = json.loads(await reader.readexactly(length))
                if request["method"] == "tools/call":
                    seen.append((request["params"]["name"], request["params"]["arguments"]))
                result = {"structuredContent": {"results": [], "orders": []}}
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
            await client.search("pen")
            await client.search("pen", category="office", max_price_inr=250, max_results=2)
            await client.orders()
            await client.orders("M-1")

        assert seen == [
            ("search_catalog", {"query": "pen"}),
            ("search_catalog", {"query": "pen", "category": "office",
                                "max_price_inr": 250, "max_results": 2}),
            ("list_orders", {}),
            ("list_orders", {"mission_id": "M-1"}),
        ]

    asyncio.run(run())


def _missions(client_cls, token, url):
    if client_cls is Client:
        return Client(token, url).missions()
    return asyncio.run(AsyncClient(token, url).missions())


def _place(client_cls, token, url):
    if client_cls is Client:
        return Client(token, url).place("approval-1")
    return asyncio.run(AsyncClient(token, url).place("approval-1"))


@pytest.mark.parametrize("client_cls", [Client, AsyncClient])
def test_clients_say_when_the_merchant_is_not_running(client_cls):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}/mcp"
    with pytest.raises(RuntimeError) as exc_info:
        _missions(client_cls, "s3cret-token", url)
    assert str(exc_info.value) == (
        f"No merchant service is running at {url}. Start sellable-merchant and try again.")
    cause = exc_info.value.__cause__
    if client_cls is Client:
        assert isinstance(cause, URLError)
        cause = cause.reason
    assert isinstance(cause, ConnectionRefusedError)


@contextmanager
def _merchant_that_drops_orders(reset):
    """Answer the handshake, then read a whole tools/call and hang up without a reply."""
    received = []
    server = socket.create_server(("127.0.0.1", 0))

    def serve():
        while True:
            try:
                conn, _ = server.accept()
            except OSError:  # the test closed the server
                return
            with conn, conn.makefile("rb") as stream:
                length = 0
                while (line := stream.readline()) not in (b"\r\n", b""):
                    if line.lower().startswith(b"content-length:"):
                        length = int(line.split(b":", 1)[1])
                if not length:  # the wake-up connection below
                    return
                request = json.loads(stream.read(length))
                received.append(request["method"])
                if request["method"] == "tools/call":
                    if reset:  # close with RST instead of FIN
                        linger = struct.pack("hh" if hasattr(socket, "SIO_RCVALL") else "ii", 1, 0)
                        conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, linger)
                    continue
                body = (json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": {}}).encode()
                        if "id" in request else b"")
                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(body)).encode()
                             + b"\r\nConnection: close\r\n\r\n" + body)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    port = server.getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}/mcp", received
    finally:
        socket.create_connection(("127.0.0.1", port), timeout=5).close()
        thread.join(timeout=5)
        server.close()


@pytest.mark.parametrize("client_cls", [Client, AsyncClient])
@pytest.mark.parametrize("reset", [False, True])
def test_a_connection_lost_after_sending_is_not_reported_as_not_running(client_cls, reset):
    with _merchant_that_drops_orders(reset) as (url, received):
        with pytest.raises((RuntimeError, OSError)) as exc_info:
            _place(client_cls, "s3cret-token", url)
    message = str(exc_info.value)
    assert "running" not in message
    assert "sellable-merchant" not in message
    assert "s3cret-token" not in message
    # The order may have been placed, so it must not be sent again.
    assert received == ["initialize", "notifications/initialized", "tools/call"]


@pytest.mark.parametrize("client_cls", [Client, AsyncClient])
@pytest.mark.parametrize("extra", [{}, {"justification": "Gift for a colleague"}])
def test_propose_sends_justification_only_when_given(client_cls, extra, monkeypatch):
    client = client_cls.__new__(client_cls)
    sent = {}

    def record(tool, **args):
        sent.update(args)
        if client_cls is AsyncClient:
            return asyncio.sleep(0)

    monkeypatch.setattr(client, "call", record)
    result = client.propose("M-1", "PAD-21", 1, **extra)
    if client_cls is AsyncClient:
        asyncio.run(result)

    assert sent == {"mission_id": "M-1", "items": [{"sku": "PAD-21", "qty": 1}], **extra}
