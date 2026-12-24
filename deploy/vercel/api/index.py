"""Route Vercel rewrites to the public, simulated SELLABLE handler."""
import os
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from mcp_server.http_server import Handler

# Vercel replaces X-Forwarded-For with the real client. Without this, all visitors share one rate limit.
os.environ.setdefault("SELLABLE_TRUSTED_PROXY_HOPS", "1")


class handler(Handler):
    sandbox = True
    origins = ("*",)

    def do_GET(self):
        if self.path == "/index.html":
            page = Path(__file__).resolve().parents[1] / "index.html"
            return self._send(200, page.read_bytes(), "text/html; charset=utf-8")
        return super().do_GET()

    def parse_request(self):
        if not super().parse_request():
            return False
        route = parse_qs(urlsplit(self.path).query).get("route", [""])[0]
        self.path = "/" + route if route in ("mcp", "check", "storefront", "proof", "health", "stats", "index.html") else "/missing"
        return True
