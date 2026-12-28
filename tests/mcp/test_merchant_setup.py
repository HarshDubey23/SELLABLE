import errno
import subprocess

import pytest

from mcp_server import merchant, sources

CATALOG = (
    "sku,name,category,price_paise,stock\n"
    "A1,Desk,office,1500,3\n"
    "B1,Mouse,electronics,2500,5\n"
)


def run_main(monkeypatch, capsys, tmp_path, *argv, port=0):
    monkeypatch.setenv("SELLABLE_AGENT_TOKEN", "a" * 32)
    monkeypatch.setenv("SELLABLE_REVIEW_TOKEN", "b" * 32)
    monkeypatch.setattr(
        "sys.argv",
        ["sellable-merchant", *argv, "--data", str(tmp_path / "data"),
         "--budget", "1000", "--port", str(port)],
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
