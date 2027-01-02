"""The remote MCP transport (Streamable HTTP), driven over real HTTP like a hosted client would."""
from __future__ import annotations

import gzip
import http.client
import json
import os
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[2]
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "pytest", "version": "1"}}}


def _serve_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "mcp_server.server", "serve", *args],
        cwd=ROOT, input="", capture_output=True, encoding="utf-8", timeout=10,
    )


def test_serve_help():
    result = _serve_cli("--help")
    assert result.returncode == 0
    assert "--http" in result.stdout and "--sandbox" in result.stdout


@pytest.mark.parametrize("args", [("--sandbox",), ("--host", "localhost"), ("--port", "8765")])
def test_serve_http_options_require_http(args):
    result = _serve_cli(*args)
    assert result.returncode == 2
    assert "require --http" in result.stderr


@pytest.mark.parametrize(("service", "host"), [
    ("http_server", "127.0.0.1"),
    ("http_server", "0.0.0.0"),
    ("merchant", "127.0.0.1"),
])
def test_http_bind_uses_socket_address_without_hostname_lookup(monkeypatch, service, host):
    from mcp_server import http_server, merchant

    module = http_server if service == "http_server" else merchant
    monkeypatch.setattr(socket, "getfqdn", Mock(side_effect=AssertionError("unexpected hostname lookup")))
    # Bind an ephemeral port without listening on the public interface.
    with module.ThreadingHTTPServer((host, 0), module.Handler, bind_and_activate=False) as server:
        server.server_bind()
        address, port = server.socket.getsockname()
        assert server.server_name == address == host
        assert server.server_port == port != 0


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Client:
    def __init__(self, port: int):
        self.port = port
        self.base = f"http://127.0.0.1:{port}"

    def post(self, body, sid: str | None = None, path: str = "/mcp", headers: dict | None = None):
        h = {"Content-Type": "application/json", **(headers or {})}
        if sid:
            h["Mcp-Session-Id"] = sid
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), headers=h)
        try:
            r = urllib.request.urlopen(req, timeout=10)
            raw = r.read()
            return r.status, r.headers, json.loads(raw) if raw else None
        except urllib.error.HTTPError as err:
            return err.code, err.headers, err.read().decode()

    def tool(self, sid: str, name: str, **args):
        st, _, body = self.post({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                 "params": {"name": name, "arguments": args}}, sid)
        assert st == 200, body
        return body["result"]["structuredContent"]


class Server(Client):
    def __init__(self, tmp: Path, *extra: str, env: dict | None = None):
        super().__init__(_free_port())
        e = {**os.environ, "PYTHONPATH": str(ROOT), "SELLABLE_MCP_QUIET": "1",
             "SELLABLE_SANDBOX_ROOT": str(tmp / "sbx"), "SELLABLE_HOME": str(tmp / "private"),
             **(env or {})}
        self.p = subprocess.Popen([sys.executable, "-m", "mcp_server.server", "serve", "--http",
                                   "--port", str(self.port), *extra], cwd=ROOT, env=e,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                urllib.request.urlopen(self.base + "/health", timeout=1)
                return
            except OSError:
                time.sleep(0.1)
        raise RuntimeError("server did not start")

    def close(self):
        self.p.terminate()
        self.p.wait(timeout=10)


@pytest.fixture
def sandbox(tmp_path):
    s = Server(tmp_path, "--sandbox")
    yield s
    s.close()


def _init(s: Client, path: str = "/mcp") -> str:
    st, headers, body = s.post(INIT, path=path)
    assert st == 200 and body["result"]["serverInfo"]["name"] == "sellable"
    sid = headers.get("Mcp-Session-Id")
    assert sid
    assert s.post({"jsonrpc": "2.0", "method": "notifications/initialized"}, sid)[0] == 202
    return sid


def test_http11_reuses_connection_across_requests(sandbox):
    conn = http.client.HTTPConnection("127.0.0.1", sandbox.port, timeout=5)
    try:
        conn.request("POST", "/mcp", json.dumps(INIT))
        sock = conn.sock
        response = conn.getresponse()
        assert response.version == 11 and response.status == 200
        assert len(response.read()) == int(response.headers["Content-Length"])
        headers = {"Mcp-Session-Id": response.headers["Mcp-Session-Id"]}
        notification = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})
        for method, body, status in [("POST", notification, 202), ("DELETE", None, 204),
                                     ("GET", None, 405)]:
            conn.request(method, "/mcp", body, headers)
            response = conn.getresponse()
            assert response.status == status
            data = response.read()
            if status == 204:
                assert data == b""
                assert "Content-Length" not in response.headers
            else:
                assert len(data) == int(response.headers["Content-Length"])
            assert conn.sock is sock
    finally:
        conn.close()


def test_repeated_refusals_with_a_body_reach_the_client(tmp_path):
    server = Server(tmp_path, env={"SELLABLE_MCP_TOKEN": "s3cret"})
    try:
        for _ in range(40):
            status, headers, body = server.post({"private": "discard-me"})
            assert status == 401
            assert headers["Connection"] == "close"
            assert headers["WWW-Authenticate"] == "Bearer"
            assert json.loads(body) == {"error": "missing or wrong bearer token"}
    finally:
        server.close()


def test_refusal_does_not_wait_for_a_missing_body(sandbox):
    conn = http.client.HTTPConnection("127.0.0.1", sandbox.port, timeout=3)
    try:
        conn.request("POST", "/missing", headers={"Content-Length": "1000000000"})
        response = conn.getresponse()
        assert response.status == 404
        assert response.getheader("Connection") == "close"
        assert json.loads(response.read()) == {"error": "not found"}
    finally:
        conn.close()


def test_discard_stops_at_content_length_or_byte_limit():
    from io import BytesIO

    from mcp_server._http import DISCARD_LIMIT, discard_body

    handler = Mock()
    handler.headers = http.client.HTTPMessage()
    handler.headers["Content-Length"] = "3"
    handler.rfile = BytesIO(b"abcNEXT")
    discard_body(handler)
    assert handler.rfile.read() == b"NEXT"

    handler.headers.replace_header("Content-Length", str(10**12))
    handler.rfile = BytesIO(b"x" * (DISCARD_LIMIT + 1))
    discard_body(handler)
    assert handler.rfile.tell() == DISCARD_LIMIT


def test_discard_deadline_is_shared_across_reads(monkeypatch):
    from mcp_server import _http

    handler = Mock()
    handler.headers = http.client.HTTPMessage()
    handler.headers["Content-Length"] = "100"
    handler.connection.gettimeout.return_value = None
    handler.rfile.read1.return_value = b"x"
    # The sender keeps making progress, but the total time budget expires.
    clock = iter([0, 0, _http.DISCARD_TIMEOUT / 2, _http.DISCARD_TIMEOUT])
    monkeypatch.setattr(_http, "monotonic", lambda: next(clock))
    _http.discard_body(handler)
    assert handler.rfile.read1.call_count == 2
    assert [c.args[0] for c in handler.connection.settimeout.call_args_list] == [
        _http.DISCARD_TIMEOUT, _http.DISCARD_TIMEOUT / 2, None,
    ]


def test_early_return_closes_connection_with_unread_body(sandbox):
    conn = http.client.HTTPConnection("127.0.0.1", sandbox.port, timeout=5)
    try:
        conn.request("POST", "/missing", "{}")
        response = conn.getresponse()
        assert response.status == 404
        assert response.headers["Connection"] == "close"
        response.read()
    finally:
        conn.close()


def test_sandbox_session_buys_once_inside_its_signed_mission(sandbox):
    sid = _init(sandbox, "/mcp?budget=1000&category=books&forbid=electronics")
    m = sandbox.tool(sid, "list_missions")["missions"][0]
    assert m["budget"] == "₹1,000.00" and m["allowed_categories"] == ["books"]
    book = sandbox.tool(sid, "search_catalog", category="books", max_results=1)["results"][0]
    v = sandbox.tool(sid, "propose_purchase", mission_id=m["mission_id"],
                     items=[{"sku": book["sku"], "qty": 1}])
    assert v["decision"] == "APPROVE"
    assert sandbox.tool(sid, "place_order", approval_id=v["approval_id"])["status"] == "PAID"
    assert sandbox.tool(sid, "place_order", approval_id=v["approval_id"])["status"] == "REFUSED"
    over = sandbox.tool(sid, "propose_purchase", mission_id=m["mission_id"],
                        items=[{"sku": book["sku"], "qty": 50}])
    assert over["decision"] == "REJECT" and over["rule_id"] == "R1_BUDGET"
    assert sandbox.tool(sid, "verify_audit_log")["ok"] is True


def test_sessions_are_isolated(sandbox):
    a, b = _init(sandbox), _init(sandbox)
    status, _, proof = sandbox.post({}, path="/proof")
    assert status == 200 and proof["passed"] and proof["orders"] == 1
    assert proof["basket"]["decision"] == "REJECT"
    _, _, smaller = sandbox.post({}, path="/proof", headers={"X-Book-Count": "5"})
    assert smaller["passed"] and smaller["basket"]["decision"] == "APPROVE"
    assert sandbox.post({}, path="/proof", headers={"X-Book-Count": "0"})[0] == 400
    assert sandbox.tool(a, "list_orders")["orders"] == []
    ma = sandbox.tool(a, "list_missions")["missions"][0]
    book = sandbox.tool(a, "search_catalog", category="books", max_results=1)["results"][0]
    v = sandbox.tool(a, "propose_purchase", mission_id=ma["mission_id"],
                     items=[{"sku": book["sku"], "qty": 1}])
    # session b can neither see a's mission nor redeem a's approval
    assert ma["mission_id"] not in [m["mission_id"] for m in sandbox.tool(b, "list_missions")["missions"]]
    assert sandbox.tool(b, "place_order", approval_id=v["approval_id"])["status"] == "REFUSED"


@pytest.fixture
def embedded_sandbox(tmp_path, monkeypatch):
    from mcp_server import http_server as hs

    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path / "private"))
    monkeypatch.setenv("SELLABLE_SANDBOX_ROOT", str(tmp_path / "sandbox"))
    monkeypatch.setenv("SELLABLE_MCP_QUIET", "1")
    monkeypatch.setattr(hs, "_sessions", {})
    monkeypatch.setattr(hs, "_hits", {})
    monkeypatch.setattr(hs, "_stats", dict.fromkeys(hs._stats, 0))

    class Sandbox(hs.Handler):
        sandbox = True

    with hs.ThreadingHTTPServer(("127.0.0.1", 0), Sandbox) as http:
        worker = threading.Thread(target=http.serve_forever, daemon=True)
        worker.start()
        try:
            yield Client(http.server_port)
        finally:
            http.shutdown()
            worker.join(timeout=5)


def test_sandbox_orders_overlap_in_separate_stores(embedded_sandbox, tmp_path, monkeypatch):
    from mcp_server import http_server as hs
    from mcp_server import store

    client = embedded_sandbox
    a, b = _init(client), _init(client)
    homes = {sid: Path(hs._sessions[sid]["home"]) for sid in (a, b)}
    assert homes[a] != homes[b]
    missions, approvals = {}, {}
    for sid in (a, b):
        mission, = client.tool(sid, "list_missions")["missions"]
        missions[sid] = mission["mission_id"]
        proposal = client.tool(sid, "propose_purchase", mission_id=missions[sid],
                               items=[{"sku": "XKIDS-001", "qty": 1}])
        approvals[sid] = proposal["approval_id"]
    assert missions[a] != missions[b]

    entered, release = threading.Event(), threading.Event()
    place = hs.core.TOOL_FUNCS["place_order"]

    def hold_first_order(approval_id):
        if approval_id == approvals[a]:
            entered.set()  # Inside store.locked(), before reading the approval.
            assert release.wait(10)
        assert store.home() == homes[a if approval_id == approvals[a] else b]
        return place(approval_id)

    monkeypatch.setitem(hs.core.TOOL_FUNCS, "place_order", hold_first_order)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(client.tool, a, "place_order", approval_id=approvals[a])
        try:
            assert entered.wait(5)
            second = pool.submit(client.tool, b, "place_order", approval_id=approvals[b])
            assert second.result(timeout=5)["status"] == "PAID"
            assert not first.done()
            # A still holds its SQLite write lock. B has committed and released its own.
            with closing(sqlite3.connect(homes[a] / "lock.db", timeout=0)) as db:
                with pytest.raises(sqlite3.OperationalError, match="locked"):
                    db.execute("BEGIN IMMEDIATE")
            with closing(sqlite3.connect(homes[b] / "lock.db", timeout=0)) as db:
                db.execute("BEGIN IMMEDIATE")
            assert not (homes[a] / "orders.json").exists()
            assert (homes[b] / "orders.json").is_file()
            assert os.environ["SELLABLE_HOME"] == str(tmp_path / "private")
        finally:
            release.set()
        assert first.result(timeout=5)["status"] == "PAID"

    for sid in (a, b):
        mission, = client.tool(sid, "list_missions")["missions"]
        order, = client.tool(sid, "list_orders")["orders"]
        assert mission["mission_id"] == order["mission_id"] == missions[sid]
        assert json.loads((homes[sid] / "orders.json").read_text(encoding="utf-8")) == {order["order_id"]: order}
        assert client.tool(sid, "verify_audit_log")["ok"]
    assert not (tmp_path / "private").exists()
    assert hs._stats["orders"] == hs._stats["proposals"] == 2


def test_gc_only_removes_sandbox_directories(embedded_sandbox, tmp_path):
    from mcp_server import http_server as hs

    sid = _init(embedded_sandbox)
    sandbox = Path(hs._sessions[sid]["home"])
    private = tmp_path / "private"
    private.mkdir()
    with hs._lock:
        hs._sessions[sid]["seen"] = 0
        hs._sessions["private"] = {"home": str(private), "seen": 0, "sandbox": False, "lock": threading.Lock()}
        hs._gc()
        assert not hs._sessions
    assert not sandbox.exists()
    assert private.is_dir()


def test_gc_and_delete_protect_running_session(embedded_sandbox, monkeypatch):
    from mcp_server import http_server as hs

    client = embedded_sandbox
    sid = _init(client)
    home = Path(hs._sessions[sid]["home"])
    entered, release, deleting = threading.Event(), threading.Event(), threading.Event()

    def hold():
        entered.set()
        assert release.wait(10)
        return {"orders": []}

    delete = hs.Handler.do_DELETE

    def started_delete(handler):
        deleting.set()
        delete(handler)

    monkeypatch.setitem(hs.core.TOOL_FUNCS, "list_orders", hold)
    monkeypatch.setattr(hs.Handler, "do_DELETE", started_delete)
    with ThreadPoolExecutor(max_workers=2) as pool:
        call = pool.submit(client.tool, sid, "list_orders")
        try:
            assert entered.wait(5)
            with hs._lock:
                hs._sessions[sid]["seen"] = 0
                hs._gc()
                assert sid in hs._sessions
            pending = pool.submit(_method_response, client.port, "DELETE", "/mcp", {"Mcp-Session-Id": sid})
            assert deleting.wait(5)
            with pytest.raises(TimeoutError):
                pending.result(timeout=0.2)
            assert home.is_dir()
        finally:
            release.set()
        assert call.result(timeout=5) == {"orders": []}
        assert pending.result(timeout=5)[0] == 204
    assert not home.exists()
    assert client.post({"id": 1, "method": "ping"}, sid)[0] == 404


def test_tool_error_restores_home_on_reused_connection(embedded_sandbox, monkeypatch):
    from mcp_server import http_server as hs
    from mcp_server import store

    a, b = _init(embedded_sandbox), _init(embedded_sandbox)
    expected, = embedded_sandbox.tool(b, "list_missions")["missions"]
    before = []
    original = hs.Handler.do_POST

    def record_context(handler):
        before.append(store.home_override.get())
        original(handler)

    def fail():
        raise store.StoreError("test error")

    monkeypatch.setattr(hs.Handler, "do_POST", record_context)
    monkeypatch.setitem(hs.core.TOOL_FUNCS, "list_orders", fail)
    with closing(http.client.HTTPConnection("127.0.0.1", embedded_sandbox.port, timeout=5)) as conn:
        def call(sid, tool):
            body = {"id": 1, "method": "tools/call", "params": {"name": tool}}
            conn.request("POST", "/mcp", json.dumps(body), {"Mcp-Session-Id": sid})
            return json.loads(conn.getresponse().read())["result"]

        assert call(a, "list_orders")["isError"]
        sock = conn.sock
        assert call(b, "list_missions")["structuredContent"]["missions"][0]["mission_id"] == expected["mission_id"]
        assert sock is not None and conn.sock is sock
    assert before == [None, None]


def test_home_override_restores_nested_scopes_on_error(tmp_path, monkeypatch):
    from mcp_server import store

    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    with store.use_home(tmp_path / "outer"):
        with pytest.raises(RuntimeError):
            with store.use_home(tmp_path / "inner"):
                assert store.home() == tmp_path / "inner"
                raise RuntimeError
        assert store.home() == tmp_path / "outer"
    assert store.home() == tmp_path


def test_unknown_session_and_bad_requests(sandbox):
    assert sandbox.post({"jsonrpc": "2.0", "id": 1, "method": "ping"}, "nope")[0] == 404
    st, _, _ = sandbox.post([{"jsonrpc": "2.0", "id": 9, "method": "ping"}], _init(sandbox))
    assert st == 200
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(sandbox.base + "/mcp")
    assert e.value.code == 405


def test_non_numeric_content_length_returns_bad_request(sandbox):
    request = (
        b"POST /mcp HTTP/1.1\r\n"
        b"Host: 127.0.0.1\r\n"
        b"Content-Type: application/json\r\n"
        b"Content-Length: abc\r\n"
        b"Connection: close\r\n"
        b"\r\n"
        b"{}"
    )
    with socket.create_connection(("127.0.0.1", sandbox.port), timeout=5) as conn:
        conn.sendall(request)
        response = bytearray()
        while chunk := conn.recv(4096):
            response.extend(chunk)

    headers, separator, body = bytes(response).partition(b"\r\n\r\n")
    assert separator
    assert headers.split(b" ", 2)[1] == b"400"
    assert json.loads(body) == {"error": "bad body size"}


def test_url_cannot_widen_beyond_the_catalog(sandbox):
    sid = _init(sandbox, "/mcp?budget=99999999&category=weapons")
    m = sandbox.tool(sid, "list_missions")["missions"][0]
    assert m["budget"] == "₹1,00,000.00"          # clamped
    assert m["allowed_categories"] == ["books"]   # unknown categories ignored


@pytest.mark.parametrize("value", ["inf", "nan", "-inf"])
def test_non_finite_sandbox_budget_falls_back_to_the_default(sandbox, value):
    sid = _init(sandbox, f"/mcp?budget={value}&hours={value}")
    m = sandbox.tool(sid, "list_missions")["missions"][0]
    assert m["budget"] == "₹2,000.00"


def test_private_mode_requires_the_token(tmp_path):
    s = Server(tmp_path, env={"SELLABLE_MCP_TOKEN": "s3cret"})
    try:
        assert s.post(INIT)[0] == 401
        st, headers, _ = s.post(INIT, headers={"Authorization": "Bearer s3cret"})
        assert st == 200 and headers.get("Mcp-Session-Id")
    finally:
        s.close()


@pytest.mark.parametrize(("host", "scheme"), [
    ("192.168.1.5:8765", "http"),
    ("[::1]:8765", "http"),
    ("localhost:8765", "http"),
    ("example.com", "https"),
    ("[::1", "https"),        # malformed: urlsplit raises, the page must still load
    ("[foo]:1", "https"),
])
def test_landing_uses_http_for_localhost_and_ip_addresses(host, scheme):
    from mcp_server.http_server import landing

    page = landing(host, True)
    assert f"{scheme}://{host}/mcp" in page


def test_a_wrong_token_with_a_non_ascii_letter_gets_401(tmp_path):
    s = Server(tmp_path, env={"SELLABLE_MCP_TOKEN": "s3cret"})
    try:
        assert s.post(INIT, headers={"Authorization": "Bearer café"})[0] == 401
        st, headers, _ = s.post(INIT, headers={"Authorization": "Bearer s3cret"})
        assert st == 200 and headers.get("Mcp-Session-Id")
    finally:
        s.close()


@pytest.mark.parametrize("sandbox", [False, True])
def test_landing_bundles_game_and_client_without_external_build(sandbox):
    from mcp_server.http_server import landing

    page = landing("localhost:8765", sandbox)
    assert page.count("data:font/woff2;base64,") == 2
    assert 'id="cart"' in page and "sellable/cart-v1" in page and 'id="exportCase"' in page
    assert 'id="proof"' in page and 'id="share"' in page
    assert 'class="runner"' in page and 'id="lab"' in page
    assert "http://localhost:8765/mcp" in page
    assert "if (!" + str(sandbox).lower() + ")" in page
    assert "{{" not in page


def test_store_check_route_refuses_bad_input_and_rations_each_client(sandbox):
    ask = {"store": "localhost", "country": "US"}
    status, _, body = sandbox.post(ask, path="/check")
    assert status == 422 and "not a store address" in body
    assert sandbox.post({**ask, "query": "x"}, path="/check")[0] == 400
    assert [sandbox.post(ask, path="/check")[0] for _ in range(9)] == [422] * 8 + [429]
    assert sandbox.post({}, path="/proof")[0] == 200   # the other tools keep their own allowance


@pytest.fixture
def mocked_origin_server(tmp_path, monkeypatch):
    """Real loopback HTTP, but none of the four routes call a store or create a purchase."""
    from mcp_server import check, proof, storefront
    from mcp_server import http_server as hs

    monkeypatch.setattr(hs, "_hits", {})
    session = {"home": str(tmp_path), "seen": time.time(), "sandbox": True, "lock": threading.Lock()}
    monkeypatch.setattr(hs, "_sessions", {"fixture": session})
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    monkeypatch.setenv("SELLABLE_MCP_QUIET", "1")
    monkeypatch.setenv("SELLABLE_TRUSTED_PROXY_HOPS", "0")
    callbacks = {
        "/check": Mock(return_value={"mock": "/check"}),
        "/storefront": Mock(return_value={"mock": "/storefront"}),
        "/proof": Mock(return_value={"mock": "/proof"}),
        "/mcp": Mock(return_value=json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"mock": "/mcp"}})),
    }
    monkeypatch.setattr(check, "check_public", callbacks["/check"])
    monkeypatch.setattr(storefront, "lookup", callbacks["/storefront"])
    monkeypatch.setattr(proof, "check", callbacks["/proof"])
    monkeypatch.setattr(hs.core, "handle_message", callbacks["/mcp"])

    class OriginHandler(hs.Handler):
        sandbox = True
        origins = ("https://allowed.example",)

    with hs.ThreadingHTTPServer(("127.0.0.1", 0), OriginHandler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def post(path, origin="https://allowed.example", refused=False):
            # A refusal is sent before the body is read, and /proof never reads one. Closing with
            # an unread body can reset the connection on Windows, so send none in those cases.
            headers = {"Content-Type": "application/json", "Mcp-Session-Id": "fixture"}
            if origin is not None:
                headers["Origin"] = origin
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                body = {"jsonrpc": "2.0", "id": 1, "method": "ping"} if path == "/mcp" else {}
                conn.request("POST", path, None if refused or path == "/proof" else json.dumps(body), headers)
                response = conn.getresponse()
                return response.status, response.headers, json.loads(response.read())
            finally:
                conn.close()

        try:
            yield post, callbacks, hs
        finally:
            server.shutdown()
            thread.join(timeout=5)


@pytest.mark.parametrize("path", ["/check", "/storefront", "/proof", "/mcp"])
def test_blocked_origin_is_forbidden_without_consuming_rate_limit(mocked_origin_server, path):
    post, callbacks, hs = mocked_origin_server
    for origin in ("https://blocked.example", "null", "https://allowed.example.evil.example"):
        status, headers, body = post(path, origin, refused=True)
        assert status == 403 and body == {"error": "origin not allowed"}
        assert "Retry-After" not in headers
        assert headers["Access-Control-Allow-Origin"] == "null"
        assert not hs._hits
        callbacks[path].assert_not_called()

    # An allowed origin and a client with no Origin still reach the mock.
    for origin in ("https://allowed.example", None):
        status, headers, body = post(path, origin)
        assert status == 200
        assert headers["Access-Control-Allow-Origin"] == (origin or "*")
        assert (body["result"] if path == "/mcp" else body) == {"mock": path}
    assert callbacks[path].call_count == 2
    assert len(hs._hits["127.0.0.1"]) == 2
    if path == "/check":
        assert len(hs._hits["check 127.0.0.1"]) == 2
    else:
        assert "check 127.0.0.1" not in hs._hits


@pytest.mark.parametrize("path", ["/check", "/storefront", "/proof", "/mcp"])
def test_general_rate_limit_retry_after_and_blocked_origin_precedence(mocked_origin_server, path):
    post, callbacks, hs = mocked_origin_server
    key = "127.0.0.1"
    hs._hits[key] = [time.time()] * (hs.RATE_PER_MIN - 1)
    assert post(path)[0] == 200
    assert len(hs._hits[key]) == hs.RATE_PER_MIN

    status, headers, body = post(path, refused=True)
    assert status == 429 and "error" in body
    assert headers["Retry-After"] == ("30" if path == "/mcp" else "60")
    assert callbacks[path].call_count == 1
    assert len(hs._hits[key]) == hs.RATE_PER_MIN + 1
    if path == "/check":
        assert len(hs._hits["check " + key]) == 1  # the shared limit short-circuits the check limit

    counts = {bucket: list(hits) for bucket, hits in hs._hits.items()}
    status, headers, body = post(path, "https://blocked.example", refused=True)
    assert status == 403 and body == {"error": "origin not allowed"}
    assert "Retry-After" not in headers
    assert hs._hits == counts
    assert callbacks[path].call_count == 1


def test_check_specific_rate_limit_retry_after(mocked_origin_server):
    post, callbacks, hs = mocked_origin_server
    key = "check 127.0.0.1"
    hs._hits[key] = [time.time()] * (hs.CHECKS_PER_MIN - 1)
    assert post("/check")[0] == 200
    status, headers, body = post("/check", refused=True)
    assert status == 429 and "error" in body
    assert headers["Retry-After"] == "60"
    assert callbacks["/check"].call_count == 1
    assert len(hs._hits[key]) == hs.CHECKS_PER_MIN + 1
    assert len(hs._hits["127.0.0.1"]) == 2

    counts = {bucket: list(hits) for bucket, hits in hs._hits.items()}
    assert post("/check", "https://blocked.example", refused=True)[0] == 403
    assert hs._hits == counts
    assert post("/storefront")[0] == 200  # only /check has exhausted its separate allowance
    assert callbacks["/storefront"].call_count == 1


def test_spoofed_forwarded_for_does_not_escape_the_rate_limit(sandbox):
    """#52: a fresh X-Forwarded-For per request used to be a fresh rate-limit key."""
    codes = [sandbox.post({"jsonrpc": "2.0", "id": 1, "method": "ping"}, "nope",
                          headers={"X-Forwarded-For": f"10.0.{i // 256}.{i % 256}"})[0]
             for i in range(95)]
    assert 429 in codes


def test_client_ip_trusts_only_the_proxy_appended_entries():
    from mcp_server.http_server import _client_ip
    assert _client_ip("1.1.1.1", "6.6.6.6", 0) == "1.1.1.1"
    assert _client_ip("1.1.1.1", "", 1) == "1.1.1.1"
    # The client wrote 6.6.6.6; our one proxy appended the real 2.2.2.2.
    assert _client_ip("1.1.1.1", "6.6.6.6, 2.2.2.2", 1) == "2.2.2.2"
    assert _client_ip("1.1.1.1", "6.6.6.6, 2.2.2.2, 3.3.3.3", 2) == "2.2.2.2"


def test_new_addresses_do_not_reset_an_active_client(monkeypatch):
    from mcp_server import http_server as hs
    monkeypatch.setattr(hs, "_hits", {})
    for _ in range(hs.RATE_PER_MIN):
        hs._limited("9.9.9.9")
    for i in range(5001):
        hs._limited(f"fake-{i}")
    assert hs._limited("9.9.9.9") is True


@pytest.mark.parametrize("mode, env, origin, status", [
    ((), {}, "https://other-site.example", 403),
    ((), {}, "http://other-site.example:8765", 403),   # a name rebound to 127.0.0.1
    ((), {}, "http://localhost.other-site.example", 403),
    ((), {}, "null", 403),                             # a sandboxed frame
    ((), {}, None, 200),                               # desktop clients and SDKs send no Origin
    ((), {}, "http://localhost:6274", 200),
    ((), {}, "http://127.0.0.1:8765", 200),
    ((), {"SELLABLE_ALLOWED_ORIGINS": "https://my-app.example"}, "https://my-app.example", 200),
    ((), {"SELLABLE_ALLOWED_ORIGINS": "https://my-app.example"}, "https://other-site.example", 403),
    ((), {"SELLABLE_MCP_TOKEN": "t"}, "https://other-site.example", 200),   # the token is the guard
    (("--sandbox",), {}, "https://other-site.example", 200),
])
def test_websites_cannot_reach_a_private_server_that_has_no_token(tmp_path, mode, env, origin, status):
    s = Server(tmp_path, *mode, env=env)
    try:
        headers = {"Authorization": "Bearer t", **({"Origin": origin} if origin else {})}
        got, sent, _ = s.post(INIT, headers=headers)
        assert got == status
        assert (sent.get("Mcp-Session-Id") is not None) == (status == 200)
    finally:
        s.close()


def _serve(tmp_path, *args: str, env: dict | None = None):
    e = {**os.environ, "PYTHONPATH": str(ROOT), "SELLABLE_HOME": str(tmp_path), **(env or {})}
    return subprocess.run([sys.executable, "-m", "mcp_server.server", "serve", "--http", *args],
                          cwd=ROOT, env=e, capture_output=True, text=True, encoding="utf-8",
                          timeout=30)


def test_out_of_range_port_is_one_clear_error(tmp_path):
    r = _serve(tmp_path, "--sandbox", "--port", "70000")
    assert r.returncode != 0
    assert "cannot listen on 127.0.0.1:70000:" in r.stderr
    assert "Traceback" not in r.stderr


def test_bad_port_env_is_an_argparse_error(tmp_path):
    r = _serve(tmp_path, "--sandbox", env={"PORT": "abc"})
    assert r.returncode == 2
    assert "argument --port: invalid int value: 'abc'" in r.stderr


def _post_bytes(s: Server, body: bytes, sid: str | None = None):
    headers = {"Content-Type": "application/json"}
    if sid:
        headers["Mcp-Session-Id"] = sid
    req = urllib.request.Request(s.base + "/mcp", data=body, headers=headers)
    try:
        r = urllib.request.urlopen(req, timeout=10)
        return r.status, r.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()


@pytest.mark.parametrize("body", [
    b'{"a":"\xff"}',                      # not UTF-8
    b"[" * 100000 + b"]" * 100000,        # nested past the recursion limit
    b'{"a":' + b"1" * 5000 + b"}",        # more digits than int() accepts
])
def test_bad_body_bytes_get_a_parse_error_and_the_server_keeps_serving(sandbox, body):
    sid = _init(sandbox)
    status, raw = _post_bytes(sandbox, body, sid)
    assert status == 400
    assert json.loads(raw)["error"]["code"] == -32700

    status, _, reply = sandbox.post({"jsonrpc": "2.0", "id": 2, "method": "ping"}, sid)
    assert status == 200 and reply["result"] == {}


def test_tool_call_with_non_object_params_gets_an_error_reply(sandbox):
    sid = _init(sandbox)
    status, _, reply = sandbox.post({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": [1]}, sid)
    assert status == 200 and reply["id"] == 2 and reply["error"]["code"] == -32602


@pytest.mark.parametrize("token", ["", "short", "a" * 31, "é" * 32])
def test_public_http_rejects_invalid_tokens(tmp_path, token):
    result = _serve(
        tmp_path,
        "--host", "0.0.0.0",
        env={"SELLABLE_MCP_TOKEN": token},
    )
    assert result.returncode == 1
    assert "32+ ASCII characters" in result.stderr
    assert "openssl rand -hex 24" in result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize("token", ["a" * 32, "a" * 48])
def test_public_http_accepts_valid_tokens(tmp_path, token):
    s = Server(
        tmp_path,
        "--host", "0.0.0.0",
        env={"SELLABLE_MCP_TOKEN": token},
    )
    try:
        assert s.post(INIT)[0] == 401
        status, _, _ = s.post(
            INIT,
            headers={"Authorization": f"Bearer {token}"},
        )
        assert status == 200
    finally:
        s.close()


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
def test_loopback_http_accepts_short_token(tmp_path, host):
    s = Server(
        tmp_path,
        "--host", host,
        env={"SELLABLE_MCP_TOKEN": "short"},
    )
    try:
        status, _, _ = s.post(
            INIT,
            headers={"Authorization": "Bearer short"},
        )
        assert status == 200
    finally:
        s.close()


def test_public_sandbox_does_not_require_token(tmp_path):
    s = Server(
        tmp_path,
        "--sandbox",
        "--host", "0.0.0.0",
        env={"SELLABLE_MCP_TOKEN": ""},
    )
    try:
        _init(s)
    finally:
        s.close()


@pytest.mark.parametrize("value", ["one", "1.5", "-1", "two hops"])
def test_a_bad_proxy_hop_count_stops_the_server_before_it_listens(tmp_path, value):
    r = _serve(tmp_path, "--sandbox", env={"SELLABLE_TRUSTED_PROXY_HOPS": value})
    assert r.returncode == 1
    assert "SELLABLE_TRUSTED_PROXY_HOPS" in r.stderr and repr(value) in r.stderr
    assert "Traceback" not in r.stderr
    assert "Streamable HTTP on" not in r.stdout


@pytest.mark.parametrize("value, hops", [("", 0), ("0", 0), ("1", 1), ("2", 2), (" 1 ", 1)])
def test_a_valid_proxy_hop_count_is_read_as_written(monkeypatch, value, hops):
    from mcp_server import http_server

    monkeypatch.setenv("SELLABLE_TRUSTED_PROXY_HOPS", value)
    assert http_server._trusted_proxy_hops() == hops


def test_an_unset_proxy_hop_count_means_none(monkeypatch):
    from mcp_server import http_server

    monkeypatch.delenv("SELLABLE_TRUSTED_PROXY_HOPS", raising=False)
    assert http_server._trusted_proxy_hops() == 0


@pytest.mark.parametrize(("host", "expected"), [
    ("127.0.0.1", True),
    ("127.0.0.2", True),
    ("127.255.255.254", True),
    ("::1", True),
    ("0:0:0:0:0:0:0:1", True),
    ("localhost", True),
    ("LOCALHOST", True),
    ("0.0.0.0", False),
    ("::", False),
    ("192.168.1.5", False),
    ("10.0.0.1", False),
    ("example.com", False),
    ("localhost.example.com", False),
    ("", False),
])
def test_is_loopback_host_fails_closed(host, expected):
    from mcp_server.http_server import _is_loopback_host

    assert _is_loopback_host(host) is expected


@pytest.mark.parametrize(("host", "expected"), [
    ("::1", "[::1]"),
    ("::", "[::]"),
    ("127.0.0.1", "127.0.0.1"),
    ("127.0.0.2", "127.0.0.2"),
    ("localhost", "localhost"),
])
def test_format_host_brackets_ipv6_literals(host, expected):
    from mcp_server.http_server import _format_host

    assert _format_host(host) == expected


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.5", "example.com"])
def test_non_loopback_hosts_still_require_token(tmp_path, host):
    result = _serve(tmp_path, "--host", host, env={"SELLABLE_MCP_TOKEN": ""})
    assert result.returncode == 1
    assert "32+ ASCII characters" in result.stderr
    assert "Traceback" not in result.stderr


def _free_port_for(host: str, family: socket.AddressFamily) -> int:
    try:
        with socket.socket(family, socket.SOCK_STREAM) as s:
            s.bind((host, 0))
            return s.getsockname()[1]
    except OSError as exc:
        pytest.skip(f"cannot bind {host} on this machine: {exc}")


def _start_and_check_loopback(tmp_path: Path, host: str, family: socket.AddressFamily) -> None:
    port = _free_port_for(host, family)
    display_host = f"[{host}]" if family == socket.AF_INET6 else host
    base = f"http://{display_host}:{port}"
    env = {
        **os.environ,
        "PYTHONPATH": str(ROOT),
        "SELLABLE_MCP_QUIET": "1",
        "SELLABLE_HOME": str(tmp_path / "private"),
        "SELLABLE_MCP_TOKEN": "",
    }
    proc = subprocess.Popen(
        [sys.executable, "-m", "mcp_server.server", "serve", "--http",
         "--host", host, "--port", str(port)],
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    try:
        for _ in range(100):
            if proc.poll() is not None:
                raise AssertionError(f"server exited early: {proc.stderr.read()}")
            try:
                with urllib.request.urlopen(base + "/health", timeout=1) as resp:
                    assert resp.status == 200
                    assert json.loads(resp.read())["ok"] is True
                break
            except OSError:
                time.sleep(0.1)
        else:
            raise AssertionError(f"server on {base} did not start")
        banner = proc.stdout.readline()
        assert f"http://{display_host}:{port}/mcp" in banner
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def test_loopback_ipv4_127_0_0_2_starts_without_token(tmp_path):
    _start_and_check_loopback(tmp_path, "127.0.0.2", socket.AF_INET)


def test_loopback_ipv6_starts_without_token_and_prints_bracketed_url(tmp_path):
    if not socket.has_ipv6:
        pytest.skip("IPv6 not supported by Python build")
    _start_and_check_loopback(tmp_path, "::1", socket.AF_INET6)


def _method_response(port, method, path, headers=None, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        response = conn.getresponse()
        return response.status, response.headers, response.read()
    finally:
        conn.close()


@pytest.mark.parametrize("method,path,allow", [
    ("PUT", "/mcp?ignored=yes", "POST, DELETE, OPTIONS"),
    ("PATCH", "/", "GET, HEAD, OPTIONS"),
    ("TRACE", "/health", "GET, HEAD, OPTIONS"),
    ("BREW", "/stats", "GET, HEAD, OPTIONS"),
    ("POST", "/index.html", "GET, HEAD, OPTIONS"),
    ("GET", "/proof", "POST, OPTIONS"),
    ("DELETE", "/check", "POST, OPTIONS"),
    ("PUT", "/storefront", "POST, OPTIONS"),
    ("PUT", "/missing", None),
])
def test_unsupported_methods_return_json(sandbox, method, path, allow):
    status, headers, body = _method_response(sandbox.port, method, path)
    assert status == (405 if allow else 404)
    assert headers["Content-Type"] == "application/json"
    assert headers.get("Allow") == allow
    assert json.loads(body)["error"]


@pytest.mark.parametrize("path", ["/mcp", "/missing", "/proof"])
def test_unsupported_methods_check_origin_and_token_first(tmp_path, path):
    s = Server(tmp_path, env={"SELLABLE_MCP_TOKEN": "fixture-token",
                              "SELLABLE_ALLOWED_ORIGINS": "https://allowed.example"})
    try:
        status, headers, body = _method_response(s.port, "PUT", path, {
            "Origin": "https://blocked.example", "Authorization": "Bearer wrong"})
        assert status == 403 and json.loads(body) == {"error": "origin not allowed"}
        assert headers.get("Allow") is None
        status, headers, body = _method_response(s.port, "PUT", path)
        assert status == 401 and json.loads(body) == {"error": "missing or wrong bearer token"}
        assert headers.get("Allow") is None and headers["WWW-Authenticate"] == "Bearer"
        status, headers, body = _method_response(s.port, "PUT", path, {"Authorization": "Bearer fixture-token"})
        assert status == (405 if path == "/mcp" else 404)
        assert headers.get("Allow") == ("POST, DELETE, OPTIONS" if path == "/mcp" else None)
        assert json.loads(body)["error"]
    finally:
        s.close()


def test_unsupported_method_closes_connection_with_unread_body(sandbox):
    status, headers, body = _method_response(sandbox.port, "PATCH", "/mcp", {"Content-Length": "2"})
    assert status == 405 and headers["Connection"] == "close"
    assert json.loads(body)["error"]


def test_staged_vercel_handler_resolves_route_before_method_gate(tmp_path):
    """Exercise the actual public website handler, not a fake subclass of it."""
    site = tmp_path / "site"
    subprocess.run([sys.executable, "deploy/vercel/build.py", "sellable-mcp.vercel.app", str(site)],
                   cwd=ROOT, check=True)
    env = {**os.environ, "PYTHONPATH": str(site), "SELLABLE_HOME": str(tmp_path / "private"),
           "SELLABLE_SANDBOX_ROOT": str(tmp_path / "sandbox"), "SELLABLE_MCP_QUIET": "1"}
    script = ("from api.index import handler; "
              "from mcp_server._http import ThreadingHTTPServer; "
              "server = ThreadingHTTPServer(('127.0.0.1', 0), handler); "
              "print(server.server_port, flush=True); server.serve_forever()")
    process = subprocess.Popen([sys.executable, "-c", script], cwd=site, env=env,
                               stdout=subprocess.PIPE, encoding="utf-8")
    try:
        port = int(process.stdout.readline())
        status, headers, body = _method_response(port, "GET", "/api/index?route=mcp")
        assert status == 405
        assert headers["Allow"] == "POST, DELETE, OPTIONS"
        assert headers["Content-Type"] == "application/json"
        assert "does not open an SSE stream" in json.loads(body)["error"]
        status, head_headers, body = _method_response(port, "HEAD", "/api/index?route=mcp")
        assert status == 405 and head_headers["Allow"] == headers["Allow"]
        assert head_headers["Content-Length"] == headers["Content-Length"] and not body
        status, headers, body = _method_response(port, "PUT", "/api/index?route=mcp")
        assert status == 405 and headers["Allow"] == "POST, DELETE, OPTIONS"
        assert headers["Content-Type"] == "application/json" and json.loads(body)["error"]
        status, headers, body = _method_response(port, "GET", "/api/index?route=health")
        assert status == 200 and json.loads(body) == {"ok": True, "sandbox": True}
        status, headers, body = _method_response(port, "GET", "/api/index?route=index.html")
        assert status == 200 and headers["Content-Type"].startswith("text/html") and body
        status, headers, body = _method_response(port, "PUT", "/api/index?route=unknown")
        assert status == 404 and headers.get("Allow") is None and json.loads(body)["error"]
        status, headers, body = _method_response(port, "OPTIONS", "/api/index?route=mcp")
        assert status == 204 and not body and "POST" in headers["Access-Control-Allow-Methods"]
    finally:
        process.terminate()
        process.wait(timeout=10)


# Issue #455 regression tests: sandbox category and forbid normalization.
@pytest.mark.parametrize("category", ["stationery", "Stationery", "STATIONERY",
                                     "%20stationery%20", "%20Stationery%20"])
def test_sandbox_normalizes_category_case_and_spaces(sandbox, category):
    sid = _init(sandbox, f"/mcp?category={category}")
    mission = sandbox.tool(sid, "list_missions")["missions"][0]
    assert mission["allowed_categories"] == ["stationery"]
    assert mission["forbidden_categories"] == ["electronics"]


def test_sandbox_normalizes_repeated_categories(sandbox):
    sid = _init(sandbox, "/mcp?category=books&category=Stationery")
    mission = sandbox.tool(sid, "list_missions")["missions"][0]
    assert mission["allowed_categories"] == ["books", "stationery"]
    assert mission["forbidden_categories"] == ["electronics"]


@pytest.mark.parametrize(("path", "expected"), [
    ("/mcp?category=books&category=unknown", ["books"]),
    ("/mcp?category=unknown", ["books"]),
])
def test_sandbox_ignores_unknown_categories(sandbox, path, expected):
    sid = _init(sandbox, path)
    mission = sandbox.tool(sid, "list_missions")["missions"][0]
    assert mission["allowed_categories"] == expected
    assert mission["forbidden_categories"] == ["electronics"]


@pytest.mark.parametrize("forbid", ["stationery", "Stationery", "STATIONERY",
                                   "%20stationery%20", "%20Stationery%20"])
def test_sandbox_normalizes_forbid_case_and_spaces(sandbox, forbid):
    sid = _init(sandbox, f"/mcp?category=books&forbid={forbid}")
    mission = sandbox.tool(sid, "list_missions")["missions"][0]
    assert mission["allowed_categories"] == ["books"]
    assert mission["forbidden_categories"] == ["stationery"]


@pytest.mark.parametrize("path", [
    "/mcp?category=books&forbid=unknown",
    "/mcp?category=books&forbid=unknown&forbid=invalid",
    "/mcp?category=books&forbid=%20%20",
    "/mcp?category=books&forbid=",
])
def test_sandbox_forbid_unknown_restores_default_electronics(sandbox, path):
    sid = _init(sandbox, path)
    mission = sandbox.tool(sid, "list_missions")["missions"][0]
    assert mission["allowed_categories"] == ["books"]
    assert mission["forbidden_categories"] == ["electronics"]


@pytest.mark.parametrize("path", [
    "/mcp?category=books&forbid=stationery&forbid=unknown",
    "/mcp?category=books&forbid=Stationery&forbid=unknown",
])
def test_sandbox_forbid_mixed_keeps_recognized_entries(sandbox, path):
    sid = _init(sandbox, path)
    mission = sandbox.tool(sid, "list_missions")["missions"][0]
    assert mission["allowed_categories"] == ["books"]
    assert mission["forbidden_categories"] == ["stationery"]


def test_sandbox_restored_forbidden_category_rejects_proposal(sandbox):
    sid = _init(sandbox, "/mcp?category=electronics&forbid=unknown&budget=100000")
    mission = sandbox.tool(sid, "list_missions")["missions"][0]
    assert mission["allowed_categories"] == ["electronics"]
    assert mission["forbidden_categories"] == ["electronics"]
    sku = sandbox.tool(sid, "search_catalog", category="electronics", max_results=1)["results"][0]["sku"]
    result = sandbox.tool(sid, "propose_purchase", mission_id=mission["mission_id"],
                         items=[{"sku": sku, "qty": 1}])
    assert result["decision"] == "REJECT"
    assert result["rule_id"] == "R2_FORBIDDEN"


@pytest.mark.parametrize("version", ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"])
def test_protocol_version_header_accepts_negotiated_version(sandbox, version):
    init = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": version, "capabilities": {},
                       "clientInfo": {"name": "pytest", "version": "1"}}}
    status, headers, body = sandbox.post(init)
    assert status == 200 and body["result"]["protocolVersion"] == version
    sid = headers["Mcp-Session-Id"]

    st, _, _ = sandbox.post({"jsonrpc": "2.0", "method": "notifications/initialized"}, sid,
                            headers={"MCP-Protocol-Version": version})
    assert st == 202
    st, _, reply = sandbox.post({"jsonrpc": "2.0", "id": 2, "method": "ping"}, sid,
                                headers={"mcp-protocol-version": version})
    assert st == 200 and reply["result"] == {}
    del_status, _, _ = _method_response(sandbox.port, "DELETE", "/mcp",
                                        {"Mcp-Session-Id": sid, "MCP-Protocol-Version": version})
    assert del_status == 204


@pytest.mark.parametrize("bad_version", ["1999-01-01", "", "   ", "2025-06-18 extra"])
def test_unsupported_protocol_version_header_returns_400(sandbox, bad_version):
    sid = _init(sandbox)
    status, headers, body = sandbox.post({"jsonrpc": "2.0", "id": 2, "method": "ping"}, sid,
                                         headers={"MCP-Protocol-Version": bad_version})
    assert status == 400
    assert headers["Content-Type"] == "application/json"
    assert "MCP-Protocol-Version" in json.loads(body)["error"]

    # Bad header on DELETE must not destroy the active session.
    del_status, _, del_body = _method_response(
        sandbox.port, "DELETE", "/mcp",
        {"Mcp-Session-Id": sid, "MCP-Protocol-Version": bad_version})
    assert del_status == 400 and "MCP-Protocol-Version" in json.loads(del_body)["error"]

    # Session is still alive when using a missing header (treated as 2025-03-26).
    st, _, reply = sandbox.post({"jsonrpc": "2.0", "id": 3, "method": "ping"}, sid)
    assert st == 200 and reply["result"] == {}


def test_unsupported_protocol_version_on_initialize_does_not_create_session(sandbox):
    with urllib.request.urlopen(sandbox.base + "/stats", timeout=5) as resp:
        active_before = json.loads(resp.read())["active_sessions"]
    status, headers, body = sandbox.post(INIT, headers={"MCP-Protocol-Version": "1999-01-01"})
    assert status == 400
    assert "Mcp-Session-Id" not in headers
    assert "MCP-Protocol-Version" in json.loads(body)["error"]
    with urllib.request.urlopen(sandbox.base + "/stats", timeout=5) as resp:
        assert json.loads(resp.read())["active_sessions"] == active_before


@pytest.mark.parametrize("wrong_version", ["2025-03-26", "2024-11-05"])
def test_mismatched_protocol_version_header_returns_400(sandbox, wrong_version):
    sid = _init(sandbox)  # negotiates 2025-06-18
    status, _, body = sandbox.post({"jsonrpc": "2.0", "id": 2, "method": "ping"}, sid,
                                   headers={"MCP-Protocol-Version": wrong_version})
    assert status == 400
    assert "does not match session version" in json.loads(body)["error"]

    del_status, _, del_body = _method_response(
        sandbox.port, "DELETE", "/mcp",
        {"Mcp-Session-Id": sid, "MCP-Protocol-Version": wrong_version})
    assert del_status == 400 and "does not match session version" in json.loads(del_body)["error"]

    # Session remains valid when called with its negotiated version.
    st, _, reply = sandbox.post({"jsonrpc": "2.0", "id": 3, "method": "ping"}, sid,
                                headers={"MCP-Protocol-Version": "2025-06-18"})
    assert st == 200 and reply["result"] == {}


def test_duplicate_protocol_version_header_returns_400(sandbox):
    sid = _init(sandbox)
    payload = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}).encode()
    request = (
        b"POST /mcp HTTP/1.1\r\n"
        b"Host: 127.0.0.1\r\n"
        b"Content-Type: application/json\r\n"
        + f"Mcp-Session-Id: {sid}\r\n".encode()
        + b"MCP-Protocol-Version: 2025-06-18\r\n"
        + b"MCP-Protocol-Version: 1999-01-01\r\n"
        + f"Content-Length: {len(payload)}\r\n".encode()
        + b"Connection: close\r\n\r\n"
        + payload
    )
    with socket.create_connection(("127.0.0.1", sandbox.port), timeout=5) as conn:
        conn.sendall(request)
        response = bytearray()
        while chunk := conn.recv(4096):
            response.extend(chunk)
    head, _, body = bytes(response).partition(b"\r\n\r\n")
    assert head.split(b" ", 2)[1] == b"400"
    assert "MCP-Protocol-Version" in json.loads(body)["error"]


def test_protocol_version_check_runs_after_origin_and_auth(tmp_path):
    s = Server(tmp_path, env={"SELLABLE_MCP_TOKEN": "fixture-token",
                              "SELLABLE_ALLOWED_ORIGINS": "https://allowed.example"})
    try:
        st, _, body = s.post(INIT, headers={"Origin": "https://blocked.example",
                                            "MCP-Protocol-Version": "1999-01-01"})
        assert st == 403 and json.loads(body) == {"error": "origin not allowed"}
        st, _, body = s.post(INIT, headers={"Authorization": "Bearer wrong",
                                            "MCP-Protocol-Version": "1999-01-01"})
        assert st == 401 and json.loads(body) == {"error": "missing or wrong bearer token"}
        st, _, body = s.post(INIT, headers={"Authorization": "Bearer fixture-token",
                                            "MCP-Protocol-Version": "1999-01-01"})
        assert st == 400 and "MCP-Protocol-Version" in json.loads(body)["error"]
    finally:
        s.close()


def _raw_http(port: int, method: str, path: str, headers: dict[str, str] | None = None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request(method, path, headers=headers or {})
        resp = conn.getresponse()
        return resp.status, resp.headers, resp.read()
    finally:
        conn.close()


def test_landing_supports_gzip_etag_304_head_and_multiple_hosts(sandbox):
    # 1. Plain GET without gzip
    status, headers, raw_body = _raw_http(sandbox.port, "GET", "/", {"Accept-Encoding": "identity"})
    assert status == 200
    assert headers.get("Content-Encoding") is None
    etag = headers.get("ETag")
    assert etag
    assert headers.get("Cache-Control") == "no-cache"
    assert headers.get("Vary") == "Accept-Encoding"
    assert int(headers["Content-Length"]) == len(raw_body)

    # gzip;q=0 must also serve uncompressed HTML
    st_q0, h_q0, body_q0 = _raw_http(sandbox.port, "GET", "/", {"Accept-Encoding": "gzip;q=0, *;q=1"})
    assert st_q0 == 200
    assert h_q0.get("Content-Encoding") is None
    assert body_q0 == raw_body

    # 2. GET with gzip returns smaller compressed payload that decompresses to raw_body
    st_gz, h_gz, gz_body = _raw_http(sandbox.port, "GET", "/", {"Accept-Encoding": "gzip, deflate"})
    assert st_gz == 200
    assert h_gz.get("Content-Encoding") == "gzip"
    assert h_gz.get("ETag") == etag
    assert h_gz.get("Cache-Control") == "no-cache"
    assert h_gz.get("Vary") == "Accept-Encoding"
    assert len(gz_body) < len(raw_body)
    assert gzip.decompress(gz_body) == raw_body

    # 3. Matching If-None-Match returns 304 with no body (exact, comma-separated, and strong form)
    for inm in (etag, f'"other", {etag}', etag.removeprefix("W/"), "*"):
        st_304, h_304, body_304 = _raw_http(
            sandbox.port, "GET", "/", {"Accept-Encoding": "gzip", "If-None-Match": inm},
        )
        assert st_304 == 304
        assert body_304 == b""
        assert h_304.get("Content-Length") is None
        assert h_304.get("ETag") == etag
        assert h_304.get("Vary") == "Accept-Encoding"

    # 4. Old/stale ETag returns 200 with full body
    st_old, h_old, body_old = _raw_http(
        sandbox.port, "GET", "/", {"Accept-Encoding": "gzip", "If-None-Match": '"stale-etag"'},
    )
    assert st_old == 200
    assert h_old.get("Content-Encoding") == "gzip"
    assert gzip.decompress(body_old) == raw_body

    # 5. HEAD returns headers with no body (200 and 304)
    st_head, h_head, head_body = _raw_http(sandbox.port, "HEAD", "/", {"Accept-Encoding": "gzip"})
    assert st_head == 200
    assert head_body == b""
    assert h_head.get("Content-Encoding") == "gzip"
    assert h_head.get("ETag") == etag
    assert int(h_head["Content-Length"]) == len(gz_body)

    st_head_304, _, head_304_body = _raw_http(
        sandbox.port, "HEAD", "/", {"Accept-Encoding": "gzip", "If-None-Match": etag},
    )
    assert st_head_304 == 304
    assert head_304_body == b""

    # 6. Two different Host headers get distinct ETags and rendered URLs
    st_a, h_a, body_a = _raw_http(
        sandbox.port, "GET", "/", {"Host": "alpha.example", "Accept-Encoding": "gzip"},
    )
    st_b, h_b, body_b = _raw_http(
        sandbox.port, "GET", "/", {"Host": "beta.example", "Accept-Encoding": "gzip"},
    )
    assert st_a == 200 and st_b == 200
    assert h_a["ETag"] != h_b["ETag"]
    assert b"https://alpha.example/mcp" in gzip.decompress(body_a)
    assert b"https://beta.example/mcp" in gzip.decompress(body_b)
    # Alpha's ETag must not satisfy Beta
    st_cross, _, _ = _raw_http(
        sandbox.port, "GET", "/", {"Host": "beta.example", "If-None-Match": h_a["ETag"]},
    )
    assert st_cross == 200

    # 7. JSON routes stay unchanged (no gzip or ETag added)
    for route in ("/health", "/stats"):
        st_j, h_j, body_j = _raw_http(sandbox.port, "GET", route, {"Accept-Encoding": "gzip"})
        assert st_j == 200
        assert h_j.get("Content-Encoding") is None
        assert h_j.get("ETag") is None
        assert json.loads(body_j)


def test_landing_payload_cache_is_bounded():
    from mcp_server import http_server as hs

    hs._landing_payload.cache_clear()
    for i in range(hs.LANDING_CACHE_SIZE + 10):
        hs._landing_payload(f"host-{i}.example", True)
    assert hs._landing_payload.cache_info().currsize == hs.LANDING_CACHE_SIZE

