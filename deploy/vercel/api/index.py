"""Route Vercel rewrites to the public, simulated SELLABLE handler."""
from urllib.parse import parse_qs, urlsplit

from mcp_server.http_server import Handler


class handler(Handler):
    sandbox = True
    origins = ("*",)

    def parse_request(self):
        if not super().parse_request():
            return False
        route = parse_qs(urlsplit(self.path).query).get("route", [""])[0]
        self.path = "/" + route
        return True
