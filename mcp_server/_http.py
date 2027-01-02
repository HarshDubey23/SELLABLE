"""HTTP server shared by the MCP transport and the merchant service."""
from http import server
from pathlib import Path
from socketserver import TCPServer
from time import monotonic

# Cover modest oversize requests on both servers without trusting the advertised size.
DISCARD_LIMIT = 512 * 1024
DISCARD_TIMEOUT = 0.25


def discard_body(handler: server.BaseHTTPRequestHandler) -> None:
    """Best effort before closing: unread bytes can reset the connection on Windows."""
    lengths = handler.headers.get_all("Content-Length", [])
    if "Transfer-Encoding" in handler.headers or len(lengths) != 1:
        return
    length = lengths[0].strip()
    if not length.isascii() or not length.isdigit():
        return
    # Avoid converting an arbitrarily long decimal string.
    digits = length.lstrip("0")
    if not digits:
        return
    remaining = DISCARD_LIMIT
    if len(digits) <= len(str(DISCARD_LIMIT)):
        remaining = min(int(digits), DISCARD_LIMIT)
    deadline = monotonic() + DISCARD_TIMEOUT
    previous = handler.connection.gettimeout()
    try:
        while remaining:
            budget = deadline - monotonic()
            if budget <= 0:
                break
            handler.connection.settimeout(budget)
            # read1 uses buffered bytes or at most one socket read. A slow sender
            # cannot extend the deadline by sending one byte per timeout.
            chunk = handler.rfile.read1(min(remaining, 8192))
            if not chunk:
                break
            remaining -= len(chunk)
    except OSError:
        pass  # Timeout or disconnect: still attempt the original response.
    finally:
        handler.connection.settimeout(previous)


class ThreadingHTTPServer(server.ThreadingHTTPServer):
    """Use the bound address as the server name without a reverse DNS lookup."""

    # Set by the merchant service after binding.
    agent: str
    operator: str
    store_home: Path

    def server_bind(self) -> None:
        # HTTPServer.server_bind calls getfqdn, which can stall startup for tens of seconds.
        TCPServer.server_bind(self)
        # Read back the assigned port for port 0 and ignore IPv6 flow/scope fields.
        host, self.server_port = self.server_address[:2]
        self.server_name = str(host)
