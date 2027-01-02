"""Every tool's real `structuredContent` matches the `outputSchema` it declares."""
from __future__ import annotations

import http.client
import json
import threading

import pytest
from jsonschema import Draft202012Validator

from mcp_server import merchant, server, store
from mcp_server._http import ThreadingHTTPServer
from mcp_server.output_schemas import OUTPUT_SCHEMAS
from tests.mcp.test_http_transport import INIT, _init, sandbox  # noqa: F401  (fixture)
from tests.mcp.test_mcp_server import Client, cli

SKU = "XKIDS-001"


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    monkeypatch.setenv("SELLABLE_MCP_QUIET", "1")
    return tmp_path


def _mission(home, *extra: str) -> str:
    r = cli(home, "mission", "new", "--budget", "2000", "--category", "books",
            "--forbid", "electronics", *extra)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)["mission_id"]


def _rpc(method: str, params: dict | None = None, version: str | None = "2025-06-18") -> dict:
    msg = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    return json.loads(server.handle_message(msg, version=version))["result"]


def _checked(tool: str, **arguments) -> dict:
    """Call a tool and validate what it returned against its own schema."""
    out = _rpc("tools/call", {"name": tool, "arguments": arguments})["structuredContent"]
    Draft202012Validator(OUTPUT_SCHEMAS[tool]).validate(out)
    return out


def _basket(qty: int = 1) -> list[dict]:
    return [{"sku": SKU, "qty": qty}]


def test_every_tool_declares_a_valid_object_schema():
    assert set(OUTPUT_SCHEMAS) == set(server.TOOL_FUNCS)
    for schema in OUTPUT_SCHEMAS.values():
        Draft202012Validator.check_schema(schema)
        assert schema["type"] == "object"


@pytest.mark.parametrize("version", [None, "2024-11-05", "2025-03-26"])
def test_older_or_unknown_clients_get_no_output_schema(version):
    assert all("outputSchema" not in t for t in _rpc("tools/list", version=version)["tools"])


def test_current_clients_get_every_output_schema():
    listed = _rpc("tools/list")["tools"]
    assert {t["name"]: t["outputSchema"] for t in listed} == OUTPUT_SCHEMAS
    # Listing for a new client must not leave the field behind for an old one.
    assert all("outputSchema" not in t for t in server.TOOLS)


@pytest.mark.parametrize("asked, expected, listed", [
    ("2025-11-25", "2025-11-25", True),
    ("2025-06-18", "2025-06-18", True),
    ("2025-03-26", "2025-03-26", False),
    ("2024-11-05", "2024-11-05", False),
    ("1999-01-01", "2025-11-25", True),
])
def test_stdio_uses_the_version_it_negotiated(home, asked, expected, listed):
    client = Client(home)
    try:
        init = client.call("initialize", {"protocolVersion": asked, "capabilities": {},
                                          "clientInfo": {"name": "pytest", "version": "0"}})
        assert init["result"]["protocolVersion"] == expected
        tools = client.call("tools/list", {})["result"]["tools"]
    finally:
        client.close()
    assert all(("outputSchema" in t) is listed for t in tools)


@pytest.mark.parametrize("asked, listed", [("2025-11-25", True), ("2025-06-18", True), ("2024-11-05", False)])
def test_http_keeps_the_version_for_each_session(sandbox, asked, listed):  # noqa: F811
    _init(sandbox)  # another session on 2025-06-18 must not affect this one
    params = {**INIT["params"], "protocolVersion": asked}
    status, headers, _ = sandbox.post({**INIT, "params": params})
    assert status == 200
    _, _, body = sandbox.post({"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                              headers["Mcp-Session-Id"])
    assert all(("outputSchema" in t) is listed for t in body["result"]["tools"])


def test_read_tools_match_their_schemas(home):
    assert _checked("list_missions")["missions"] == []
    _mission(home, "--max-item-price", "900", "--confirm-over", "1500")
    assert _checked("list_missions")["missions"][0]["max_item_price"]
    assert _checked("search_catalog", max_results=1)["next_cursor"]
    assert _checked("search_catalog", category="no-such-category")["valid_categories"]
    assert _checked("search_catalog", query="!!!")["count"] == 0
    assert "error" in _checked("search_catalog", cursor="bad")
    assert _checked("get_product", sku=SKU)["sku"] == SKU
    assert "error" in _checked("get_product", sku="NOPE")
    assert _checked("list_categories")["categories"]
    assert _checked("get_policy")["rules"]
    assert "error" in _checked("get_order", order_id="ord_missing")
    assert _checked("list_orders")["orders"] == []
    assert "error" in _checked("list_orders", mission_id="m_missing")
    assert _checked("verify_audit_log")["ok"] is True


def test_purchase_and_order_results_match_their_schemas(home):
    mid = _mission(home)
    refused = [
        _checked("propose_purchase", mission_id=mid, items=[]),
        _checked("propose_purchase", mission_id="msn_missing", items=_basket()),
        _checked("propose_purchase", mission_id=mid, items=[{"sku": "NOPE", "qty": 1}]),
        _checked("propose_purchase", mission_id=mid, items=_basket(50)),
    ]
    assert [r["decision"] for r in refused] == ["REJECT"] * 4
    approved = _checked("propose_purchase", mission_id=mid, items=_basket())
    assert approved["decision"] == "APPROVE"
    assert _checked("list_approvals", mission_id=mid)["approvals"]
    assert "error" in _checked("list_approvals", mission_id="msn_missing")
    order = _checked("place_order", approval_id=approved["approval_id"])
    assert order["status"] == "PAID"
    assert _checked("place_order", approval_id=approved["approval_id"])["status"] == "REFUSED"
    assert _checked("get_order", order_id=order["order_id"])["order_id"] == order["order_id"]
    assert _checked("list_orders")["orders"]


def test_confirmation_refusal_matches_its_schema(home):
    mid = _mission(home, "--confirm-over", "1")
    approved = _checked("propose_purchase", mission_id=mid, items=_basket())
    refused = _checked("place_order", approval_id=approved["approval_id"])
    assert refused["rule_id"] == "CONFIRM_UNAVAILABLE"


def test_pending_review_matches_its_schema(home):
    mid = _mission(home)
    with merchant.transaction() as db:
        db.execute("CREATE TABLE records(kind TEXT,id TEXT,body TEXT,PRIMARY KEY(kind,id))")
        db.execute("CREATE TABLE audit(seq INTEGER PRIMARY KEY,body TEXT)")
        store.save_missions({mid: json.loads((home / "missions.json").read_text("utf-8"))[mid]})
        pending = _checked("propose_purchase", mission_id=mid, items=_basket())
        assert pending["decision"] == "PENDING"
        assert _checked("place_order", approval_id=pending["approval_id"])["status"] == "REFUSED"
        assert _checked("list_approvals", mission_id=mid)["approvals"][0]["decision"] == "PENDING"
        merchant.decide(pending["approval_id"], "APPROVED")
        assert _checked("list_approvals", mission_id=mid)["approvals"][0]["decision"] == "APPROVE"


def test_broken_audit_log_matches_its_schema(home):
    (home / "audit.jsonl").write_text("not json\n", encoding="utf-8")
    assert _checked("verify_audit_log")["ok"] is False


@pytest.mark.parametrize("tool, wrong", [
    ("get_product", {"sku": SKU}),
    ("propose_purchase", {"decision": "APPROVE"}),
    ("place_order", {"status": "PAID"}),
    ("verify_audit_log", {"ok": True, "entries": 0}),
])
def test_schemas_refuse_incomplete_results(tool, wrong):
    assert not Draft202012Validator(OUTPUT_SCHEMAS[tool]).is_valid(wrong)


@pytest.mark.parametrize("header, listed", [("2025-06-18", True), (None, False)])
def test_merchant_reads_the_version_header(home, header, listed):
    _mission(home)
    with merchant.transaction() as db:
        db.execute("CREATE TABLE records(kind TEXT,id TEXT,body TEXT,PRIMARY KEY(kind,id))")
        db.execute("CREATE TABLE audit(seq INTEGER PRIMARY KEY,body TEXT)")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), merchant.Handler)
    httpd.agent, httpd.operator = "a" * 32, "o" * 32
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    headers = {"Content-Type": "application/json", "Authorization": "Bearer " + "a" * 32}
    if header:
        headers["MCP-Protocol-Version"] = header
    try:
        connection = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=10)
        connection.request("POST", "/mcp", json.dumps(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}), headers)
        tools = json.loads(connection.getresponse().read())["result"]["tools"]
        connection.close()
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
    assert all(("outputSchema" in t) is listed for t in tools)
