"""HTTP server shared by the MCP transport and the merchant service."""
from http import server
from socketserver import TCPServer


class ThreadingHTTPServer(server.ThreadingHTTPServer):
    """Use the bound address as the server name without a reverse DNS lookup."""

    def server_bind(self) -> None:
        # HTTPServer.server_bind calls getfqdn, which can stall startup for tens of seconds.
        TCPServer.server_bind(self)
        # Read back the assigned port for port 0 and ignore IPv6 flow/scope fields.
        self.server_name, self.server_port = self.server_address[:2]
