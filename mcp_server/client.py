"""Synchronous agent client for the private, sessionless merchant endpoint."""
from __future__ import annotations

import itertools
import json
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from mcp_server.sources import NoRedirect


class Client:
    def __init__(self, token: str, url: str = "http://127.0.0.1:8795/mcp"):
        u = urlsplit(url)
        if not token or u.scheme != "http" or u.hostname != "127.0.0.1" or u.username or u.path != "/mcp":
            raise ValueError("Provide a private loopback merchant endpoint and an agent token")
        self.url = url
        self._token = token
        self._ids = itertools.count(1)
        self._send("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                  "clientInfo": {"name": "sellable-python", "version": "1"}})
        self._send("notifications/initialized", {}, notify=True)

    def _send(self, method, params, notify=False):
        payload = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notify:
            payload["id"] = next(self._ids)
        req = Request(self.url, data=json.dumps(payload).encode(), headers={
            "Authorization": "Bearer " + self._token, "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream"})
        with build_opener(NoRedirect).open(req, timeout=15) as r:
            if notify:
                return
            result = json.load(r)
        if "error" in result or result.get("id") != payload["id"] or result["result"].get("isError"):
            raise RuntimeError("Merchant request failed")
        return result["result"]

    def call(self, name: str, **arguments) -> dict:
        return self._send("tools/call", {"name": name, "arguments": arguments})["structuredContent"]

    def missions(self):
        return self.call("list_missions")["missions"]

    def search_page(self, query: str = "", cursor: str | None = None):
        args = {"query": query}
        if cursor is not None:
            args["cursor"] = cursor
        return self.call("search_catalog", **args)

    def search(self, query: str = "", cursor: str | None = None):
        return self.search_page(query, cursor)["results"]

    def propose(self, mission_id: str, sku: str, qty: int):
        return self.call("propose_purchase", mission_id=mission_id, items=[{"sku": sku, "qty": qty}])

    def place(self, approval_id: str):
        return self.call("place_order", approval_id=approval_id)

    def orders(self):
        return self.call("list_orders")["orders"]

    def audit(self):
        return self.call("verify_audit_log")
