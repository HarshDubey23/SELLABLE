"""Real Chromium and local HTTP responses. No request leaves the test machine."""
import os
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import BrowserType, sync_playwright
from playwright.sync_api import Error as PlaywrightError

from mcp_server import check as sc
from mcp_server.http_server import landing

pytest.importorskip("playwright.sync_api")


@contextmanager
def _server():
    routes, hits = {}, []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            status, value = routes.get(self.path, (404, "unexpected request"))
            # Reproduce a checkout that challenges a Python download, even when
            # it copies Chromium's User-Agent. Chromium sends navigation metadata.
            if self.path == "/shopify" and self.headers.get("Sec-Fetch-Mode") != "navigate":
                status, value = 403, "Verifying your connection..."
            self.send_response(status)
            if 300 <= status < 400:
                self.send_header("Location", value)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(value.encode())

        def do_POST(self):
            hits.append("POST " + self.path)
            self.send_error(405)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield routes, hits, server.server_port
        finally:
            server.shutdown()
            worker.join()



def _browser_channel():
    channel = (os.environ.get("PLAYWRIGHT_CHANNEL") or "").strip()
    return channel or None


def _missing_browser_message(channel, exc):
    target = f"channel '{channel}'" if channel else "Playwright Chromium"
    return (
        f"No usable browser found for {target}: {exc}. "
        "Install Chromium with `python -m playwright install chromium`, "
        "or set PLAYWRIGHT_CHANNEL=msedge or PLAYWRIGHT_CHANNEL=chrome."
    )


@pytest.fixture(scope="module")
def _require_playwright_browser():
    channel = _browser_channel()
    launch_kwargs = {"channel": channel} if channel else {}
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(**launch_kwargs)
            browser.close()
    except (PlaywrightError, OSError) as exc:
        message = _missing_browser_message(channel, exc)
        if os.environ.get("GITHUB_ACTIONS") == "true":
            pytest.fail(message)
        pytest.skip(message)


@pytest.fixture
def checkout_server(monkeypatch, _require_playwright_browser):
    with _server() as (routes, hits, port):
        host = f"127.0.0.1:{port}"
        checked = []
        checkout_host = sc._checkout_host

        def allow_local_checkout(url):
            parsed = urlsplit(url)
            if parsed.scheme == "http" and parsed.netloc == host:
                return host
            return checkout_host(url)

        def only_test_server(url):
            checked.append(url)
            if url != f"https://{host}":
                raise sc.CannotCheck("outside the test server")

        monkeypatch.setattr(sc, "_checkout_host", allow_local_checkout)
        channel = _browser_channel()
        if channel:
            original_launch = BrowserType.launch

            def launch_with_channel(self, *args, **kwargs):
                kwargs.setdefault("channel", channel)
                return original_launch(self, *args, **kwargs)

            monkeypatch.setattr(BrowserType, "launch", launch_with_channel)
        monkeypatch.setattr(sc, "_require_public", only_test_server)
        yield routes, hits, checked, f"http://{host}"


@pytest.mark.parametrize("destination", [
    "https://internal.example/forbidden", "http://127.0.0.1:{port}/forbidden",
])
def test_browser_blocks_real_redirect_before_request(checkout_server, destination):
    routes, hits, checked, origin = checkout_server
    with _server() as (forbidden, forbidden_hits, port):
        routes["/start"] = (302, "/next")
        routes["/next"] = (307, destination.format(port=port))
        forbidden["/forbidden"] = (200, "Checkout <div data-cart-item>Red mug</div>")
        status, detail = sc._verify_checkout(origin + "/start", "Red mug")
    assert hits == ["/start", "/next"]
    assert forbidden_hits == []
    assert checked[:2] == [origin.replace("http:", "https:")] * 2
    assert status == "skip"
    assert "unsafe destination" in detail


def test_browser_blocks_direct_redirect_to_forbidden_server(checkout_server):
    routes, hits, _, origin = checkout_server
    with _server() as (_, forbidden_hits, port):
        routes["/start"] = (302, f"http://127.0.0.1:{port}/forbidden")
        status, detail = sc._verify_checkout(origin + "/start", "Red mug")
    assert hits == ["/start"]
    assert forbidden_hits == []
    assert status == "skip"
    assert "unsafe destination" in detail


@pytest.mark.parametrize(("item", "expected"), [
    ("Red mug", "ok"), ("Other product", "fail"), ("", "skip"),
])
def test_browser_public_redirect_and_shopify_cart_rows(checkout_server, item, expected):
    routes, hits, checked, origin = checkout_server
    routes["/start"] = (303, origin + "/checkout")
    routes["/checkout"] = (200, f"""
        <section aria-label="Recommendations"><div role="row">Red mug</div></section>
        <section aria-label="Shopping cart">
          <div role="table">
            <div hidden role="row">Red mug</div>
            <div role="row">{item}</div>
          </div>
        </section>
        <script>fetch('/write', {{method: 'POST'}})</script>
    """)
    status, detail = sc._verify_checkout(origin + "/start", "Red mug")
    assert hits == ["/start", "/checkout"]
    assert checked == [origin.replace("http:", "https:")] * 2
    assert status == expected, detail


def test_browser_blocks_redirect_on_subresource(checkout_server):
    routes, hits, _, origin = checkout_server
    with _server() as (_, forbidden_hits, port):
        routes["/start"] = (200, 'Checkout <div data-cart-item>Red mug</div><script src="/script"></script>')
        routes["/script"] = (301, f"http://127.0.0.1:{port}/forbidden")
        status, detail = sc._verify_checkout(origin + "/start", "Red mug")
    assert hits == ["/start", "/script"]
    assert forbidden_hits == []
    assert status == "skip"
    assert "unsafe destination" in detail


def test_shopify_requires_browser_navigation_and_delayed_cart_row(checkout_server):
    routes, hits, _, origin = checkout_server
    routes["/shopify"] = (200, """
        <section aria-label="Shopping cart"><div role="table"></div></section>
        <script>
          document.addEventListener("DOMContentLoaded", () => setTimeout(() => {
            document.querySelector('[role="table"]').innerHTML = '<div role="row">Red mug</div>';
          }, 1200));
        </script>
    """)
    status, detail = sc._verify_checkout(origin + "/shopify", "Red mug")
    assert hits == ["/shopify"]
    assert status == "ok", detail


def test_browser_blocks_embedded_document_even_on_allowed_host(checkout_server):
    routes, hits, _, origin = checkout_server
    routes["/start"] = (200, """
        <iframe src="/embedded"></iframe>
        <section aria-label="Shopping cart"><div role="row">Red mug</div></section>
    """)
    routes["/embedded"] = (200, '<script src="/unwanted"></script>')
    status, detail = sc._verify_checkout(origin + "/start", "Red mug")
    assert hits == ["/start"]
    assert status == "ok", detail


def test_checkout_cannot_send_requests_outside_the_guarded_page(checkout_server):
    routes, hits, _, origin = checkout_server
    with _server() as (_, forbidden_hits, port):
        routes["/start"] = (200, f"""
            <section aria-label="Shopping cart"></section>
            <script>
              window.open("http://127.0.0.1:{port}/popup");
              new WebSocket("ws://127.0.0.1:{port}/socket");
              setTimeout(() => {{
                document.querySelector('section').innerHTML = '<div role="row">Red mug</div>';
              }}, 500);
            </script>
        """)
        status, detail = sc._verify_checkout(origin + "/start", "Red mug")
    assert hits == ["/start"]
    assert forbidden_hits == []
    assert status == "ok", detail


def test_store_check_page_offers_every_accepted_country(_require_playwright_browser):
    posts = []

    def respond(route):
        if route.request.method == "GET":
            return route.fulfill(content_type="text/html", body=landing("localhost", True))
        posts.append(route.request.post_data_json)
        route.fulfill(status=422, json={"error": "stop here"})

    channel = _browser_channel()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(**({"channel": channel} if channel else {}))
        page = browser.new_page()
        page.route("**/*", respond)
        page.goto("http://localhost/#check")
        offered = page.locator("#checkCountry option").evaluate_all("o => o.map(x => x.value)")
        page.fill("#checkStore", "shop.example")
        page.select_option("#checkCountry", "NO")
        page.click("#runCheck")
        page.get_by_text("Could not check this store: stop here").wait_for()
        browser.close()
    assert offered[:3] == ["US", "GB", "CA"]
    assert offered[19] == "NZ"
    assert sorted(offered) == sorted(sc.ACCEPTED_COUNTRIES)
    assert posts == [{"store": "shop.example", "country": "NO"}]
