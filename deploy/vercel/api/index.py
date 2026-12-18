"""Route Vercel rewrites to the public, simulated SELLABLE handler."""
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from mcp_server.http_server import Handler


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
        self.path = "/" + route if route in ("mcp", "storefront", "proof", "health", "stats", "index.html") else "/missing"
        return True
