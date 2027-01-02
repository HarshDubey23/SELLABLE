import errno
import json
import subprocess
import threading
import time
from http.client import HTTPConnection

import pytest

from mcp_server import merchant, sources

CATALOG = (
    "sku,name,category,price_paise,stock\n"
    "A1,Desk,office,1500,3\n"
    "B1,Mouse,electronics,2500,5\n"
)


def run_main(monkeypatch, capsys, tmp_path, *argv, port=0, budget="1000"):
    monkeypatch.setenv("SELLABLE_AGENT_TOKEN", "a" * 32)
    monkeypatch.setenv("SELLABLE_REVIEW_TOKEN", "b" * 32)
    monkeypatch.setattr(
        "sys.argv",
        ["sellable-merchant", *argv, "--data", str(tmp_path / "data"),
         "--budget", budget, "--port", str(port)],
    )
    with pytest.raises(SystemExit) as exit_info:
        merchant.main()
    captured = capsys.readouterr()
    assert exit_info.value.code != 0
    assert "Traceback" not in captured.err
    return captured.err


def write_catalog(tmp_path, text=CATALOG):
    path = tmp_path / "products.csv"
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_help_explains_setup_without_credentials(monkeypatch, capsys):
    monkeypatch.delenv("SELLABLE_AGENT_TOKEN", raising=False)
    monkeypatch.delenv("SELLABLE_REVIEW_TOKEN", raising=False)
    monkeypatch.setattr("sys.argv", ["sellable-merchant", "--help"])

    with pytest.raises(SystemExit) as exit_info:
        merchant.main()

    captured = capsys.readouterr()
    assert exit_info.value.code == 0
    assert captured.err == ""
    help_text = " ".join(captured.out.split())
    for description in (
        "Start the local merchant service",
        "Catalog source to import",
        "CSV file path, Shopify shop domain, or WooCommerce site URL",
        "Directory for local merchant data",
        "Mission budget in whole INR",
        "Allowed catalog category",
        "Forbidden catalog category",
        "Initial mission lifetime in hours (default: 24)",
        "Local HTTP port (default: 8795)",
        "SELLABLE_AGENT_TOKEN",
        "SELLABLE_REVIEW_TOKEN",
    ):
        assert description in help_text


def test_main_bad_csv_columns(monkeypatch, capsys, tmp_path):
    path = write_catalog(tmp_path, "name,sku,category,stock\nDesk,A1,office,3\n")
    err = run_main(monkeypatch, capsys, tmp_path, "csv", path, "--allow", "office")
    assert "sellable-merchant: error: CSV is missing column: price_paise" in err


def test_main_missing_csv_file(monkeypatch, capsys, tmp_path):
    missing = str(tmp_path / "missing.csv")
    err = run_main(monkeypatch, capsys, tmp_path, "csv", missing, "--allow", "office")
    assert "sellable-merchant: error:" in err
    assert "missing.csv" in err


def test_main_woo_without_credentials(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("WC_KEY", raising=False)
    monkeypatch.delenv("WC_SECRET", raising=False)
    err = run_main(monkeypatch, capsys, tmp_path,
                   "woo", "https://shop.example.com", "--allow", "office")
    assert "WC_KEY and WC_SECRET must be set for woo" in err


def test_main_port_already_in_use(monkeypatch, capsys, tmp_path):
    def refuse(address, handler):
        raise OSError(errno.EADDRINUSE, "Address already in use")

    monkeypatch.setattr(merchant, "ThreadingHTTPServer", refuse)
    err = run_main(monkeypatch, capsys, tmp_path,
                   "csv", write_catalog(tmp_path), "--allow", "office", port=8795)
    assert "cannot listen on 127.0.0.1:8795: Address already in use" in err

def test_main_port_above_range(monkeypatch, capsys, tmp_path):
    err = run_main(monkeypatch, capsys, tmp_path,
                   "csv", write_catalog(tmp_path), "--allow", "office", port=99999)
    assert "cannot listen on 127.0.0.1:99999" in err


def test_main_negative_port(monkeypatch, capsys, tmp_path):
    err = run_main(monkeypatch, capsys, tmp_path,
                   "csv", write_catalog(tmp_path), "--allow", "office", port=-1)
    assert "cannot listen on 127.0.0.1:-1" in err


@pytest.mark.parametrize("budget, rupees", [
    ("₹2,000", 2000), ("2,000", 2000), ("1,00,000", 100_000),
])
def test_main_accepts_rupee_formatted_budget(monkeypatch, capsys, tmp_path, budget, rupees):
    seen = []

    def stop(products, budget, *policy):
        seen.append(budget)
        raise ValueError("stopped before serving")

    monkeypatch.setattr(merchant, "initialize", stop)
    err = run_main(monkeypatch, capsys, tmp_path,
                   "csv", write_catalog(tmp_path), "--allow", "office", budget=budget)
    assert "stopped before serving" in err
    assert seen == [rupees] and type(seen[0]) is int


@pytest.mark.parametrize("budget", [
    "2,00", "0,500", "1,2", "₹-500", "abc", "2000.50", "2,000.50", "₹2,000.00",
])
def test_main_refuses_malformed_or_fractional_budget(monkeypatch, capsys, tmp_path, budget):
    def unreachable(*args):
        raise AssertionError("a refused budget reached initialize")

    monkeypatch.setattr(merchant, "initialize", unreachable)
    err = run_main(monkeypatch, capsys, tmp_path,
                   "csv", write_catalog(tmp_path), "--allow", "office", budget=budget)
    assert f"--budget must be a whole amount in rupees such as 2000 or ₹2,000, got {budget!r}" in err


def test_main_grouped_budget_keeps_the_upper_limit(monkeypatch, capsys, tmp_path):
    err = run_main(monkeypatch, capsys, tmp_path,
                   "csv", write_catalog(tmp_path), "--allow", "office", budget="1,00,00,00,001")
    assert "budget must be between 1 and 1000000000 INR (got 1000000001)" in err


def test_main_unknown_allowed_category(monkeypatch, capsys, tmp_path):
    err = run_main(monkeypatch, capsys, tmp_path,
                   "csv", write_catalog(tmp_path), "--allow", "books")
    assert "unknown category books; the catalog has: electronics, office" in err


@pytest.mark.parametrize("products,budget,allowed,forbidden,hours,message", [
    ({}, 1000, ["office"], [], 24, "catalog is empty"),
    ({"A1": {"category": "office"}}, 0, ["office"], [], 24, "budget must be between"),
    ({"A1": {"category": "office"}}, 1000, ["office"], [], 0, "hours must be between"),
    ({"A1": {"category": "office"}}, 1000, [], [], 24, "--allow category is required"),
    ({"A1": {"category": "office"}}, 1000, ["office"], ["books"], 24,
     "unknown category books; the catalog has: office"),
    ({"A1": {"category": "office"}}, 1000, ["   "], [], 24,
     "blank category; the catalog has: office"),
    ({"A1": {"category": "office"}}, 1000, ["office"], ["office"], 24,
     "category office is both allowed and forbidden"),
])
def test_initialize_names_the_failed_check(products, budget, allowed, forbidden, hours, message):
    with pytest.raises(ValueError, match=message):
        merchant.initialize(products, budget, allowed, forbidden, hours)


@pytest.mark.parametrize(("failure", "message"), [
    (subprocess.CalledProcessError(1, ["shopify"], stderr=b"Not logged in for shpat_abc123\n"),
     "Shopify CLI failed: Not logged in for [redacted]"),
    (subprocess.TimeoutExpired(["shopify"], 90), "Shopify CLI timed out after 90 seconds"),
])
def test_cli_query_explains_a_shopify_failure(monkeypatch, failure, message):
    def fail(*args, **kwargs):
        raise failure

    monkeypatch.setattr(sources.subprocess, "run", fail)
    with pytest.raises(ValueError) as caught:
        sources.cli_query("shop.myshopify.com", {"query": "query { shop { id } }", "variables": {}})
    assert str(caught.value) == message


def test_initialize_normalizes_categories_and_reuses_snapshot(tmp_path, monkeypatch):
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    products = {"A1": {"category": "office"}, "B1": {"category": "electronics"},
                "C1": {"category": "stationery"}}

    monkeypatch.setattr(merchant.server, "CATALOG", {})
    merchant.initialize(products, 1000, [" Stationery ", "Office", "stationery", " office "],
                        ["Electronics ", " electronics"], 24)
    with merchant.transaction():
        missions = merchant.store.missions()
    mission, = missions.values()
    # The store sorts signed lists, but the review text follows the input order.
    assert mission["allowed_categories"] == ["office", "stationery"]
    assert mission["intent"] == "Merchant review: stationery, office"
    assert mission["forbidden_categories"] == ["electronics"]

    merchant.initialize(products, 1000, ["Stationery", "office"], ["ELECTRONICS"], 24)
    with merchant.transaction():
        assert merchant.store.missions() == missions


def test_initialize_refuses_case_insensitive_category_overlap():
    products = {"A1": {"category": "office"}}
    with pytest.raises(ValueError, match="category office is both allowed and forbidden"):
        merchant.initialize(products, 1000, [" Office"], ["office "], 24)


@pytest.mark.parametrize("send_wrong_host,send_wrong_origin", [
    (True, False),
    (False, True),
    (True, True),
])
def test_get_root_with_wrong_host_or_origin_explains_expected_address(
    send_wrong_host, send_wrong_origin
):
    import http.client
    import threading

    with merchant.ThreadingHTTPServer(("127.0.0.1", 0), merchant.Handler) as httpd:
        port = httpd.server_port
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.putrequest("GET", "/", skip_host=True)
            conn.putheader("Host", f"localhost:{port}" if send_wrong_host else f"127.0.0.1:{port}")
            if send_wrong_origin:
                conn.putheader("Origin", "https://evil.example")
            conn.endheaders()
            resp = conn.getresponse()
            body = resp.read().decode("utf-8")
            assert resp.status == 403
            assert f"http://127.0.0.1:{port}/" in body
            assert "localhost" not in body
            assert "evil.example" not in body

            conn.putrequest("POST", "/mcp", skip_host=True)
            conn.putheader("Host", f"localhost:{port}")
            conn.putheader("Content-Length", "0")
            conn.endheaders()
            post_resp = conn.getresponse()
            assert post_resp.status == 403
            assert post_resp.read() == b""
            conn.close()
        finally:
            httpd.shutdown()


def test_main_rejects_missing_csv_and_folder_paths_without_os_errors(monkeypatch, capsys, tmp_path):
    missing = str(tmp_path / "nofile.csv")
    err_missing = run_main(monkeypatch, capsys, tmp_path, "csv", missing, "--allow", "office")
    assert "nofile.csv" in err_missing
    assert "Errno" not in err_missing and "WinError" not in err_missing

    folder = tmp_path / "examples"
    folder.mkdir()
    err_dir = run_main(monkeypatch, capsys, tmp_path, "csv", str(folder), "--allow", "office")
    assert str(folder) in err_dir
    assert "folder" in err_dir
    assert "Errno" not in err_dir and "WinError" not in err_dir


def test_main_rejects_file_as_data_folder_without_modifying_it(monkeypatch, capsys, tmp_path):
    csv_file = tmp_path / "shop.csv"
    csv_file.write_text(CATALOG, encoding="utf-8")
    monkeypatch.setenv("SELLABLE_AGENT_TOKEN", "a" * 32)
    monkeypatch.setenv("SELLABLE_REVIEW_TOKEN", "b" * 32)
    monkeypatch.setattr(
        "sys.argv",
        ["sellable-merchant", "csv", str(csv_file), "--data", str(csv_file),
         "--budget", "1000", "--allow", "office", "--port", "0"],
    )
    with pytest.raises(SystemExit) as exit_info:
        merchant.main()
    captured = capsys.readouterr()
    assert exit_info.value.code == 2
    assert "--data" in captured.err
    assert str(csv_file) in captured.err
    assert "Errno" not in captured.err and "WinError" not in captured.err
    assert csv_file.read_text(encoding="utf-8") == CATALOG


@pytest.fixture
def merchant_http(tmp_path, monkeypatch):
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path / "unrelated"))
    monkeypatch.setattr(merchant.server, "CATALOG", {})
    with merchant.ThreadingHTTPServer(("127.0.0.1", 0), merchant.Handler) as http:
        http.store_home = tmp_path
        http.agent = "a" * 32
        http.operator = "b" * 32
        worker = threading.Thread(target=http.serve_forever, daemon=True)
        worker.start()
        client = HTTPConnection("127.0.0.1", http.server_port, timeout=5)
        try:
            with merchant.store.use_home(tmp_path):
                yield client
        finally:
            client.close()
            http.shutdown()
            worker.join()


def test_merchant_review_page_ignores_query_string(merchant_http):
    merchant_http.request("GET", "/")
    response = merchant_http.getresponse()
    assert response.status == 200
    expected = response.read()
    assert expected

    merchant_http.request("GET", "/?a=1")
    response = merchant_http.getresponse()
    assert response.status == 200
    assert response.getheader("Content-Type") == "text/html; charset=utf-8"
    assert response.read() == expected


@pytest.mark.parametrize("path", ["/unknown?a=1", "/mcp?a=1"])
def test_merchant_query_string_does_not_enable_other_routes(merchant_http, path):
    merchant_http.request("GET", path)
    response = merchant_http.getresponse()
    assert response.status == 404
    response.read()


def test_merchant_get_mcp(merchant_http):
    merchant_http.request("GET", "/mcp")
    response = merchant_http.getresponse()
    assert response.status == 405
    assert response.getheader("Allow") == "POST"
    assert json.loads(response.read())["error"]


@pytest.mark.parametrize("path", ["/mcp", "/reviews", "/decide"])
def test_merchant_wrong_token(merchant_http, path):
    secret = "wrong-token"
    # The server rejects unauthorized requests before reading the body.
    merchant_http.request("POST", path, headers={
        "Authorization": f"Bearer {secret}", "Content-Type": "application/json",
    })
    response = merchant_http.getresponse()
    assert response.status == 401
    assert response.getheader("WWW-Authenticate") == "Bearer"
    raw = response.read()
    assert json.loads(raw)["error"]
    assert secret.encode() not in raw


@pytest.mark.parametrize(("length", "content_type", "status", "reason"), [
    ("65537", "application/json", 413, "size"),
    ("0", "application/json", 400, "length"),
    ("-1", "application/json", 400, "length"),
    ("invalid", "application/json", 400, "length"),
    (None, "application/json", 400, "length"),
    ("2", "text/plain", 400, "Content-Type"),
])
def test_merchant_invalid_request(merchant_http, length, content_type, status, reason):
    merchant_http.putrequest("POST", "/mcp")
    merchant_http.putheader("Authorization", "Bearer " + "a" * 32)
    merchant_http.putheader("Content-Type", content_type)
    if length is not None:
        merchant_http.putheader("Content-Length", length)
    # A refusal must still arrive when the announced body is never sent.
    merchant_http.endheaders()
    response = merchant_http.getresponse()
    assert response.status == status
    assert response.getheader("Content-Type") == "application/json"
    assert reason.lower() in json.loads(response.read())["error"].lower()


def test_repeated_merchant_refusals_with_unread_bodies(merchant_http):
    auth = {"Authorization": "Bearer " + "a" * 32}
    for _ in range(20):
        for headers, body, expected in [
            ({"Authorization": "Bearer wrong"}, b"discard-me", 401),
            ({"Origin": "https://blocked.example"}, b"discard-me", 403),
            ({**auth, "Content-Type": "text/plain"}, b"discard-me", 400),
            ({**auth, "Content-Type": "application/json"}, b"x" * 70000, 413),
        ]:
            merchant_http.request("POST", "/mcp", body, headers)
            response = merchant_http.getresponse()
            assert response.status == expected
            assert b"discard-me" not in response.read()


def test_merchant_valid_requests_unchanged(merchant_http):
    merchant_http.request("GET", "/")
    response = merchant_http.getresponse()
    assert response.status == 200
    assert response.getheader("Allow") is None
    assert response.getheader("Content-Type").startswith("text/html")
    assert response.read()

    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"})
    merchant_http.request("POST", "/mcp", body, {
        "Authorization": "Bearer " + "a" * 32,
        "Content-Type": "application/json",
    })
    response = merchant_http.getresponse()
    assert response.status == 200
    assert response.getheader("WWW-Authenticate") is None
    assert json.loads(response.read()) == {"jsonrpc": "2.0", "id": 1, "result": {}}


@pytest.mark.parametrize("path,body,error", [
    ("/mcp", b"private-data", "Invalid JSON"),
    ("/reviews", b'"\xff"', "Invalid UTF-8"),
    ("/mcp", b'["private-data"]', "Expected one JSON object"),
    ("/decide", b'{}', "Missing required field: id"),
    ("/decide", b'{"decision":"DENIED"}', "Missing required field: id"),
    ("/decide", b'{"id":"private-data"}', "Missing required field: decision"),
    ("/decide", b'{"id":"unknown","decision":"DENIED"}', "No purchase has this approval ID"),
    ("/decide", b'{"id":["private-data"],"decision":"DENIED"}', "Invalid, expired or already decided request"),
])
def test_merchant_body_errors(merchant_http, monkeypatch, path, body, error):
    monkeypatch.setattr(merchant.store, "approvals", lambda: {})
    token = "a" if path == "/mcp" else "b"
    merchant_http.request("POST", path, body, {
        "Authorization": "Bearer " + token * 32,
        "Content-Type": "application/json",
    })
    response = merchant_http.getresponse()
    assert response.status == 400
    assert json.loads(response.read()) == {"error": error}


def post_decision(client, decision, aid="apv_1"):
    client.request("POST", "/decide", json.dumps({"id": aid, "decision": decision}), {
        "Authorization": "Bearer " + "b" * 32,
        "Content-Type": "application/json",
    })
    response = client.getresponse()
    return response.status, json.loads(response.read())


def save_approval(**changes):
    products = {"A1": {"name": "Desk", "category": "office", "price_paise": 1500, "stock": 3}}
    merchant.initialize(products, 1000, ["office"], [], 24)
    record = {"mission_id": "m1", "items": [["A1", 1]], "amount_paise": 1500, "proposal_hash": "h",
              "expires_at": time.time() + 600, "used": False, **changes}
    with merchant.transaction():
        merchant.store.save_approvals({"apv_1": record})


def saved_state():
    with merchant.transaction():
        return merchant.store.approvals(), merchant.store.audit_entries()


@pytest.mark.parametrize(("record", "aid", "decision", "error"), [
    ({}, "apv_unknown", "APPROVED", "No purchase has this approval ID"),
    ({}, "apv_1", "MAYBE", "The decision must be APPROVED or DENIED"),
    ({"review": "APPROVED"}, "apv_1", "DENIED", "This purchase was already approved"),
    ({"review": "DENIED"}, "apv_1", "APPROVED", "This purchase was already denied"),
    ({"review": "APPROVED", "used": True}, "apv_1", "DENIED", "This purchase was already ordered"),
    ({"expires_at": 1}, "apv_1", "APPROVED", "This purchase expired before it was decided"),
])
def test_merchant_says_why_a_decision_was_refused(merchant_http, record, aid, decision, error):
    save_approval(**record)
    before = saved_state()
    assert post_decision(merchant_http, decision, aid) == (400, {"error": error})
    assert saved_state() == before


def test_merchant_cannot_approve_a_denied_purchase(merchant_http):
    save_approval()
    assert post_decision(merchant_http, "DENIED") == (200, {"state": "DENIED"})
    denied = saved_state()
    assert denied[0]["apv_1"]["review"] == "DENIED"
    assert denied[1][-1]["body"]["type"] == "HUMAN_REVIEW"
    assert denied[1][-1]["body"]["decision"] == "DENIED"

    assert post_decision(merchant_http, "APPROVED") == (
        400, {"error": "This purchase was already denied"})
    assert saved_state() == denied


def test_merchant_accepts_a_body_with_a_utf8_bom(merchant_http):
    merchant_http.request("POST", "/mcp", b'\xef\xbb\xbf{"jsonrpc":"2.0","id":1,"method":"ping"}', {
        "Authorization": "Bearer " + "a" * 32,
        "Content-Type": "application/json",
    })
    response = merchant_http.getresponse()
    assert response.status == 200
    assert json.loads(response.read())["result"] == {}


@pytest.mark.parametrize("path", ["/mcp", "/reviews", "/decide"])
def test_merchant_rejects_deeply_nested_json(merchant_http, capsys, path):
    body = b"[" * 60_000
    token = "a" if path == "/mcp" else "b"
    merchant_http.request("POST", path, body, {
        "Authorization": "Bearer " + token * 32,
        "Content-Type": "application/json",
    })
    response = merchant_http.getresponse()
    raw = response.read()
    assert response.status == 400
    assert json.loads(raw) == {"error": "Invalid JSON"}
    assert b"[[" not in raw
    assert "Traceback" not in capsys.readouterr().err


@pytest.mark.parametrize("method,path,allow", [
    ("PUT", "/mcp", "POST"),
    ("PATCH", "/mcp", "POST"),
    ("DELETE", "/mcp", "POST"),
    ("OPTIONS", "/mcp", "POST"),
    ("GET", "/reviews", "POST"),
    ("TRACE", "/decide", "POST"),
    ("POST", "/", "GET"),
    ("HEAD", "/", "GET"),
    ("PUT", "/missing", None),
])
def test_merchant_unsupported_methods_return_json(merchant_http, method, path, allow):
    merchant_http.request(method, path)
    response = merchant_http.getresponse()
    assert response.status == (405 if allow else 404)
    assert response.getheader("Content-Type") == "application/json"
    assert response.getheader("Allow") == allow
    body = response.read()
    if method == "HEAD":
        assert not body
    else:
        assert json.loads(body)["error"]


@pytest.mark.parametrize("path", ["/mcp", "/missing"])
def test_merchant_unsupported_methods_check_origin_first(merchant_http, path):
    merchant_http.request("PUT", path, headers={"Origin": "https://blocked.example"})
    response = merchant_http.getresponse()
    assert response.status == 403
    assert response.getheader("Content-Type") == "application/json"
    assert response.getheader("Allow") is None
    assert json.loads(response.read())["error"]


@pytest.mark.parametrize("budget,hours,message", [
    (1000000001, 24, "budget must be between 1 and 1000000000 INR (got 1000000001)"),
    (100, 721, "hours must be between 1 and 720 (got 721)"),
])
def test_initialize_refuses_excessive_bounds_before_transaction(monkeypatch, budget, hours, message):
    def unreachable():
        pytest.fail("rejected bounds reached the transaction")

    monkeypatch.setattr(merchant, "transaction", unreachable)
    with pytest.raises(ValueError) as caught:
        merchant.initialize({"A1": {"category": "office"}}, budget, ["office"], [], hours)
    assert str(caught.value) == message


def test_initialize_accepts_both_maximum_bounds(tmp_path, monkeypatch):
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    monkeypatch.setattr(merchant.server, "CATALOG", {})
    before = time.time()
    merchant.initialize({"A1": {"category": "office"}}, 1000000000, ["office"], [], 720)
    after = time.time()
    with merchant.transaction():
        mission, = merchant.store.missions().values()
    assert mission["budget_paise"] == 100_000_000_000
    assert int(before + 720 * 3600) <= mission["expires_at"] <= int(after + 720 * 3600)


def test_changed_snapshot_reports_price(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path / "data"))
    monkeypatch.setattr(merchant.server, "CATALOG", {})
    path = write_catalog(tmp_path)
    merchant.initialize(sources.local(path), 1000, ["office"], [], 24)
    write_catalog(tmp_path, CATALOG.replace("1500,3", "1600,3"))
    err = run_main(monkeypatch, capsys, tmp_path, "csv", path, "--allow", "office")
    assert "SKU 'A1': price INR 15.00 -> INR 16.00" in err


@pytest.fixture
def snapshot_products(monkeypatch, tmp_path):
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path / "data"))
    monkeypatch.setattr(merchant.server, "CATALOG", {})
    return sources.local(write_catalog(tmp_path))


def test_snapshot_reports_catalog_and_policy(snapshot_products):
    products = snapshot_products
    merchant.initialize(products, 1000, ["office"], ["electronics"], 24)
    changed = {
        "A1": dict(products["A1"], stock=2, name="New Desk"),
        "C1": dict(products["B1"]),
    }
    with pytest.raises(ValueError) as caught:
        merchant.initialize(changed, 2000, ["electronics"], ["office"], 48)
    message = str(caught.value)
    for detail in (
        "Removed SKU 'B1'",
        "Added SKU 'C1'",
        "SKU 'A1': stock 3 -> 2; name changed",
        "budget INR 1000 -> INR 2000",
        "allowed categories ['office'] -> ['electronics']",
        "forbidden categories ['electronics'] -> ['office']",
        "hours 24 -> 48",
    ):
        assert detail in message


def test_legacy_snapshot_migrates_only_on_match(snapshot_products):
    products = snapshot_products
    merchant.initialize(products, 1000, ["office"], [], 24)
    with merchant.transaction() as db:
        fingerprint, = db.execute("SELECT hash FROM snapshot").fetchone()
        missions = merchant.store.missions()
        # Recreate the exact old schema in this test's temporary database.
        db.execute("DROP TABLE snapshot")
        db.execute("CREATE TABLE snapshot(hash TEXT PRIMARY KEY)")
        db.execute("INSERT INTO snapshot VALUES(?)", (fingerprint,))
    changed = dict(products, A1=dict(products["A1"], price_paise=1600))
    with pytest.raises(ValueError) as caught:
        merchant.initialize(changed, 1000, ["office"], [], 24)
    assert str(caught.value) == merchant._SNAPSHOT_ERROR
    with merchant.transaction() as db:
        assert [row[1] for row in db.execute("PRAGMA table_info(snapshot)")] == ["hash"]
        assert db.execute("SELECT hash FROM snapshot").fetchone() == (fingerprint,)
    merchant.initialize(products, 1000, ["office"], [], 24)
    with merchant.transaction() as db:
        saved = db.execute("SELECT hash, config FROM snapshot").fetchone()
        assert saved[0] == fingerprint
        assert json.loads(saved[1]) == [products, 1000, ["office"], [], 24]
    with pytest.raises(ValueError, match="price INR 15.00 -> INR 16.00"):
        merchant.initialize(changed, 1000, ["office"], [], 24)
    assert merchant.server.CATALOG is products
    merchant.initialize(products, 1000, ["office"], [], 24)
    with merchant.transaction() as db:
        assert db.execute("SELECT hash, config FROM snapshot").fetchone() == saved
        assert merchant.store.missions() == missions


@pytest.mark.parametrize("missing", ["key", "mission"])
def test_snapshot_missing_state_has_own_error(snapshot_products, missing):
    products = snapshot_products
    merchant.initialize(products, 1000, ["office"], [], 24)
    with merchant.transaction() as db:
        saved = db.execute("SELECT hash, config FROM snapshot").fetchone()
        if missing == "mission":
            db.execute("DELETE FROM records WHERE kind = ?", ("missions.json",))
    if missing == "key":
        (merchant.store.home() / "key").unlink()
    with pytest.raises(ValueError, match="Merchant state missing"):
        merchant.initialize(products, 1000, ["office"], [], 24)
    with merchant.transaction() as db:
        assert db.execute("SELECT hash, config FROM snapshot").fetchone() == saved


def test_restart_refuses_expired_mission_without_extending_it(snapshot_products):
    products = snapshot_products
    merchant.initialize(products, 1000, ["office"], [], 1)
    with merchant.transaction():
        missions = merchant.store.missions()
        mission, = missions.values()
    expires_at = mission["expires_at"]

    # A valid restart before expiry reuses the same signed mission.
    merchant.initialize(products, 1000, ["office"], [], 1, now=expires_at - 1)
    with merchant.transaction():
        assert merchant.store.missions() == missions

    for hours in (1, 48):
        with pytest.raises(ValueError) as caught:
            merchant.initialize(products, 1000, ["office"], [], hours, now=expires_at + 1)
        message = str(caught.value)
        assert "Mission expired at " in message
        assert f"({expires_at})" in message
        assert "new private data directory" in message
        assert "Snapshot or policy changed" not in message
    with merchant.transaction():
        assert merchant.store.missions() == missions


def test_snapshot_reports_ten_changes_and_omitted_count(snapshot_products):
    products = snapshot_products
    merchant.initialize(products, 1000, ["office"], [], 24)
    changed = dict(products, **{f"Z{i:02}": products["A1"] for i in range(12)})
    with pytest.raises(ValueError) as caught:
        merchant.initialize(changed, 1000, ["office"], [], 24)
    details = str(caught.value).splitlines()[1:]
    assert details == [f"Added SKU 'Z{i:02}'" for i in range(10)] + ["and 2 more"]


def test_snapshot_escapes_untrusted_identifiers_and_categories(snapshot_products):
    products = snapshot_products
    merchant.initialize(products, 1000, ["office"], [], 24)
    sku = "X\n\x1b[31m"
    category = "other\n\x1b[31m"
    changed = dict(products)
    changed[sku] = dict(products["A1"], category=category)
    with pytest.raises(ValueError) as caught:
        merchant.initialize(changed, 1000, [category], [], 24)
    message = str(caught.value)
    assert repr(sku) in message and repr(category) in message
    assert "\x1b" not in message
    assert len(message.splitlines()) == 3


def test_snapshot_bad_saved_json_never_overrides_hash(snapshot_products):
    products = snapshot_products
    merchant.initialize(products, 1000, ["office"], [], 24)
    changed = dict(products, A1=dict(products["A1"], price_paise=1600))
    misleading = json.dumps([changed, 1000, ["office"], [], 24], sort_keys=True)
    with merchant.transaction() as db:
        db.execute("UPDATE snapshot SET config = ?", (misleading,))
        saved = db.execute("SELECT hash, config FROM snapshot").fetchone()
    with pytest.raises(ValueError) as caught:
        merchant.initialize(changed, 1000, ["office"], [], 24)
    assert str(caught.value) == merchant._SNAPSHOT_ERROR
    with merchant.transaction() as db:
        assert db.execute("SELECT hash, config FROM snapshot").fetchone() == saved
    merchant.initialize(products, 1000, ["office"], [], 24)


def test_merchant_protocol_version_header_validation(snapshot_products):
    from mcp_server import server

    merchant.initialize(snapshot_products, 1000, ["office"], [], 24)
    agent_token = "a" * 32
    operator_token = "b" * 32
    srv = merchant.ThreadingHTTPServer(("127.0.0.1", 0), merchant.Handler)
    srv.agent = agent_token
    srv.operator = operator_token
    srv.store_home = merchant.store.home()
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        payload = json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": server.SUPPORTED_VERSIONS[0],
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1.0"},
            },
        }).encode()
        base_headers = {
            "Authorization": f"Bearer {agent_token}",
            "Content-Type": "application/json",
            "Content-Length": str(len(payload)),
        }

        # Unknown version -> 400 with supported versions
        conn = HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("POST", "/mcp", body=payload, headers={**base_headers, "MCP-Protocol-Version": "1999-01-01"})
        resp = conn.getresponse()
        body = json.loads(resp.read())
        assert resp.status == 400
        assert body["error"] == f"unsupported MCP-Protocol-Version; supported: {', '.join(server.SUPPORTED_VERSIONS)}"
        conn.close()

        # Two headers -> 400
        conn = HTTPConnection("127.0.0.1", port, timeout=5)
        conn.putrequest("POST", "/mcp")
        for k, v in base_headers.items():
            conn.putheader(k, v)
        conn.putheader("MCP-Protocol-Version", server.SUPPORTED_VERSIONS[0])
        conn.putheader("MCP-Protocol-Version", server.SUPPORTED_VERSIONS[-1])
        conn.endheaders(payload)
        resp = conn.getresponse()
        body = json.loads(resp.read())
        assert resp.status == 400
        assert body["error"] == f"unsupported MCP-Protocol-Version; supported: {', '.join(server.SUPPORTED_VERSIONS)}"
        conn.close()

        # Supported version -> 200
        conn = HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request(
            "POST",
            "/mcp",
            body=payload,
            headers={**base_headers, "MCP-Protocol-Version": server.SUPPORTED_VERSIONS[0]},
        )
        resp = conn.getresponse()
        assert resp.status == 200
        conn.close()

        # No header -> 200 (backwards compatibility)
        conn = HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("POST", "/mcp", body=payload, headers=base_headers)
        resp = conn.getresponse()
        assert resp.status == 200
        conn.close()
    finally:
        srv.shutdown()
        srv.server_close()


def test_initialize_usd_store_signs_usd_mission_and_formats_review(tmp_path, monkeypatch):
    from mcp_server import store
    monkeypatch.setattr(merchant.server, "CATALOG", {})
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path / "usd"))
    products = {
        "A1": {"sku": "A1", "name": "Mug", "category": "home", "price_paise": 2500, "stock": 4, "currency": "USD"},
    }
    merchant.initialize(products, 50, ["home"], [], 24)
    with merchant.transaction():
        missions = store.missions()
        assert len(missions) == 1
        mission = next(iter(missions.values()))
        assert mission["currency"] == "USD"
        assert mission["budget_paise"] == 5000
        # Seed a pending approval in that signed USD mission and verify reviews() output
        store._write("approvals.json", {
            "ap_usd": {
                "id": "ap_usd", "mission_id": mission["mission_id"], "items": [["A1", 1]],
                "amount_paise": 2500, "used": False, "expires_at": int(time.time()) + 600,
                "review": "PENDING",
            }
        })
        payload = merchant.reviews()
    row = payload["reviews"][0]
    assert row["currency"] == "USD"
    assert row["minor_digits"] == 2
    assert row["formatted_amount"] == "$25.00"


def test_initialize_jpy_store_uses_zero_decimals(tmp_path, monkeypatch):
    from mcp_server import store
    monkeypatch.setattr(merchant.server, "CATALOG", {})
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path / "jpy"))
    products = {
        "J1": {"sku": "J1", "name": "Tea", "category": "grocery", "price_paise": 1500, "stock": 10, "currency": "JPY"},
    }
    merchant.initialize(products, 5000, ["grocery"], [], 24)
    with merchant.transaction():
        mission = next(iter(store.missions().values()))
        assert mission["currency"] == "JPY"
        assert mission["budget_paise"] == 5000
        store._write("approvals.json", {
            "ap_jpy": {
                "id": "ap_jpy", "mission_id": mission["mission_id"], "items": [["J1", 1]],
                "amount_paise": 1500, "used": False, "expires_at": int(time.time()) + 600,
                "review": "PENDING",
            }
        })
        payload = merchant.reviews()
    row = payload["reviews"][0]
    assert row["currency"] == "JPY"
    assert row["minor_digits"] == 0
    assert row["formatted_amount"] == "¥1,500"


def test_initialize_refuses_mixed_currency_catalog_before_transaction(tmp_path, monkeypatch):
    monkeypatch.setattr(merchant.server, "CATALOG", {})
    data_dir = tmp_path / "mixed"
    monkeypatch.setenv("SELLABLE_HOME", str(data_dir))
    products = {
        "A1": {"sku": "A1", "name": "Desk", "category": "office", "price_paise": 1500},
        "B1": {"sku": "B1", "name": "Lamp", "category": "office", "price_paise": 2500, "currency": "USD"},
    }
    with pytest.raises(ValueError, match=r"mixes currencies.*INR.*USD"):
        merchant.initialize(products, 1000, ["office"], [], 24)
    assert not (data_dir / "merchant.sqlite3").exists()


def test_existing_inr_data_folder_opens_unchanged(tmp_path, monkeypatch):
    from mcp_server import store
    monkeypatch.setattr(merchant.server, "CATALOG", {})
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path / "inr"))
    products = {
        "A1": {"sku": "A1", "name": "Desk", "category": "office", "price_paise": 1500, "stock": 3},
    }
    merchant.initialize(products, 1000, ["office"], [], 24)
    with merchant.transaction() as db:
        first_snapshot = db.execute("SELECT hash, config FROM snapshot").fetchone()
        first_mission = next(iter(store.missions().values()))
        assert first_mission.get("currency") is None
        assert first_mission["budget_paise"] == 100_000
    # Re-opening the same INR folder succeeds with identical snapshot and mission
    merchant.initialize(products, 1000, ["office"], [], 24)
    with merchant.transaction() as db:
        assert db.execute("SELECT hash, config FROM snapshot").fetchone() == first_snapshot
        second_mission = next(iter(store.missions().values()))
        assert second_mission["mission_id"] == first_mission["mission_id"]
        assert second_mission.get("currency") is None


def test_review_lines_show_the_price_of_each_item(merchant_http, monkeypatch, tmp_path):
    catalog = {
        "PAD-21": {"sku": "PAD-21", "name": "Grid notebook", "category": "office",
                   "price_paise": 27500, "floor_paise": 27500, "ceiling_paise": 27500,
                   "stock": 50, "currency": "INR"},
        "PEN-3": {"sku": "PEN-3", "name": "Gel pen", "category": "office",
                  "price_paise": 4000, "floor_paise": 4000, "ceiling_paise": 4000,
                  "stock": 50, "currency": "INR"},
        "MUG-1": {"sku": "MUG-1", "name": "Mug", "category": "office",
                  "price_paise": 12000, "floor_paise": 12000, "ceiling_paise": 12000,
                  "stock": 50, "currency": "INR"},
    }
    monkeypatch.setattr(merchant.server, "CATALOG", catalog)
    with merchant.store.use_home(tmp_path):
        merchant.initialize_store(catalog, 5000, ["office"], [], 24)
        with merchant.transaction():
            mission = next(iter(merchant.store.missions()))

    def call(payload, token):
        merchant_http.request("POST", "/mcp", json.dumps(payload).encode(), {
            "Authorization": "Bearer " + token * 32,
            "Content-Type": "application/json",
        })
        response = merchant_http.getresponse()
        raw = response.read()
        assert response.status == 200, raw
        return json.loads(raw)

    call({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "pytest", "version": "0"}}}, "a")
    proposal = call({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
        "name": "propose_purchase", "arguments": {
            "mission_id": mission,
            "items": [{"sku": "PAD-21", "qty": 3}, {"sku": "PEN-3", "qty": 1},
                      {"sku": "MUG-1", "qty": 2}]}}}, "a")
    decision = json.loads(proposal["result"]["content"][0]["text"])
    assert decision["decision"] in ("APPROVE", "PENDING"), decision
    assert decision["approval_id"]

    merchant_http.request("POST", "/reviews", b"{}", {
        "Authorization": "Bearer " + "b" * 32,
        "Content-Type": "application/json",
    })
    response = merchant_http.getresponse()
    raw = response.read()
    assert response.status == 200, raw
    review = json.loads(raw)["reviews"][0]
    lines = review["items"]
    assert [(i["sku"], i["qty"], i["unit_paise"], i["line_paise"]) for i in lines] == [
        ("PAD-21", 3, 27500, 82500),
        ("PEN-3", 1, 4000, 4000),
        ("MUG-1", 2, 12000, 24000),
    ]
    assert sum(i["line_paise"] for i in lines) == review["amount"]
