"""Synchronous agent client for the private, sessionless merchant endpoint."""
from __future__ import annotations

import asyncio
import collections.abc
import itertools
import json
from asyncio import StreamReader, open_connection
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import SplitResult, urlsplit
from urllib.request import Request, build_opener

from mcp_server.sources import NoRedirect

DEFAULT_MCP_URL = "http://127.0.0.1:8795/mcp"
DEFAULT_HTTP_PORT = 80
DEFAULT_TIMEOUT = 15
MAX_HEADER_BYTES = 65536
MAX_RESPONSE_BYTES = 8 * 1024 * 1024


def _validate_endpoint(token: str, url: str) -> SplitResult:
    u = urlsplit(url)
    if (not token or not token.isascii() or any(ord(c) < 32 or ord(c) == 127 for c in token)
            or u.scheme != "http" or u.hostname != "127.0.0.1"
            or u.username or u.password or u.path != "/mcp" or u.query or u.fragment):
        raise ValueError("Provide a private loopback merchant endpoint and an agent token")
    return u


def _not_running(url: str) -> RuntimeError:
    # Only for a refused connection, where nothing was sent. If a connection breaks
    # later the merchant may have acted on the request, so that error is left alone.
    return RuntimeError(f"No merchant service is running at {url}. Start sellable-merchant and try again.")


def _message(obj: object, key: str) -> str | None:
    value = obj.get(key) if isinstance(obj, dict) else None
    return value if isinstance(value, str) and value.strip() else None


def _merchant_result(response: object, request_id: int | None) -> dict[str, Any]:
    fallback = "Merchant request failed"
    if not isinstance(response, dict) or response.get("id") != request_id:
        raise RuntimeError(fallback)
    if "error" in response:
        raise RuntimeError(_message(response["error"], "message") or fallback)

    result = response.get("result")
    if not isinstance(result, dict):
        raise RuntimeError(fallback)
    if result.get("isError"):
        message = _message(result.get("structuredContent"), "error")
        content = result.get("content")
        if not message and isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text":
                    message = _message(block, "text")
                    if message:
                        break
        raise RuntimeError(message or fallback)
    return result


class AsyncClient:
    def __init__(self, token: str, url: str = DEFAULT_MCP_URL) -> None:
        self.u = _validate_endpoint(token, url)
        self._port = self.u.port if self.u.port is not None else DEFAULT_HTTP_PORT
        self.url = url
        self._token = token
        self._ids = itertools.count(1)
        self._init_lock: asyncio.Lock = asyncio.Lock()
        self._is_init: bool = False


    async def _initialize(self) -> None:
        async with self._init_lock:
            if not self._is_init:
                await self._send_raw("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                          "clientInfo": {"name": "sellable-python", "version": "1"}})
                await self._send_raw("notifications/initialized", {}, notify=True)
                self._is_init = True

    async def _send(self, method: str, params: Any, notify: bool=False) -> dict[str, Any] | None:
        if not self._is_init:
            await self._initialize()
        return await self._send_raw(method, params, notify)


    async def _send_raw(self, method: str, params: Any, notify: bool=False) -> dict[str, Any] | None:
        return await asyncio.wait_for(
            self._request(method, params, notify),
            timeout=DEFAULT_TIMEOUT,
        )

    async def _request(self, method: str, params: Any, notify: bool=False) -> dict[str, Any] | None:
        try:
            reader, writer = await open_connection(self.u.hostname, self._port)
        except ConnectionRefusedError as exc:
            raise _not_running(self.url) from exc
        try:
            payload = {"jsonrpc": "2.0", "method": method, "params": params}
            if not notify:
                payload["id"] = next(self._ids)
            body = json.dumps(payload).encode("utf-8")
            headers = (
                "POST /mcp HTTP/1.1\r\n"
                f"Host: {self.u.hostname}:{self._port}\r\n"
                f"Authorization: Bearer {self._token}\r\n"
                "Content-Type: application/json\r\n"
                "Accept: application/json, text/event-stream\r\n"
                f"Content-Length: {len(body)}\r\n"
                "Connection: close\r\n"
                "\r\n"
            ).encode()
            request = headers + body
            writer.write(request)
            await writer.drain()
            return await self._response(reader, payload.get("id"), notify)

        finally:
            writer.close()
            await writer.wait_closed()

    async def _response(self, reader: StreamReader, request_id: int | None, notify: bool) -> dict[str, Any] | None:
        status_line = await reader.readline()
        parts = status_line.split(maxsplit=2)
        if (len(parts) < 2 or parts[0] not in (b"HTTP/1.0", b"HTTP/1.1")
                or len(parts[1]) != 3 or not parts[1].isdigit()):
            raise RuntimeError("Invalid HTTP status line")
        status = int(parts[1])

        headers = {}
        header_bytes = len(status_line)
        while True:
            line = await reader.readline()
            header_bytes += len(line)
            if header_bytes > MAX_HEADER_BYTES:
                raise RuntimeError("HTTP headers too large")
            if line == b"\r\n":
                break
            if not line or not line.endswith(b"\r\n"):
                raise RuntimeError("Invalid HTTP headers")
            name, separator, value = line.partition(b":")
            name = name.strip().lower()
            if not separator or not name or name in headers:
                raise RuntimeError("Invalid or duplicate HTTP header")
            headers[name] = value.strip()

        if b"transfer-encoding" in headers:
            raise RuntimeError("Unsupported HTTP transfer encoding")
        length = headers.get(b"content-length", b"")
        if not length.isdigit():
            raise RuntimeError("Invalid HTTP content length")
        content_length = int(length)
        if content_length > MAX_RESPONSE_BYTES:
            raise RuntimeError("HTTP response too large")
        body = await reader.readexactly(content_length)
        if not 200 <= status < 300:
            raise RuntimeError(f"Merchant returned HTTP {status}")
        if notify:
            return None
        try:
            result = json.loads(body)
        except (ValueError, UnicodeDecodeError) as exc:
            raise RuntimeError("Invalid merchant response") from exc
        return _merchant_result(result, request_id)

    async def call(self, name: str, **arguments: Any) -> dict[str, Any]:
        response = await self._send("tools/call", {"name": name, "arguments": arguments})
        assert response is not None  # only notifications get no response
        content: dict[str, Any] = response["structuredContent"]
        return content

    async def missions(self) -> Any:
        return (await self.call("list_missions"))["missions"]

    async def search(self, query: str = "", cursor: str | None = None, *,
                     category: str | None = None, max_price_inr: float | None = None,
                     max_results: int | None = None) -> Any:
        page = await self.search_page(query, cursor, category=category,
                                      max_price_inr=max_price_inr, max_results=max_results)
        return page["results"]

    async def iter_products(self, query: str = "", *,
                            category: str | None = None, max_price_inr: float | None = None,
                            max_results: int | None = None) -> collections.abc.AsyncIterator[dict[str, Any]]:
        """Yield every matching product, fetching each page only as it is needed.

        The same query and filters are sent with every page. Iteration stops
        after the last page, and breaking out early makes no further request:

            async for product in client.iter_products("notebook", max_results=2):
                print(product["sku"])

        Raises RuntimeError if the merchant repeats a cursor, rather than
        looping over the same page forever.
        """
        cursor: str | None = None
        seen: set[str] = set()
        while True:
            page = await self.search_page(query, cursor, category=category,
                                          max_price_inr=max_price_inr, max_results=max_results)
            for product in page["results"]:
                yield product
            cursor = page.get("next_cursor")
            if not cursor:
                return
            if cursor in seen:
                raise RuntimeError("Merchant returned a repeated search cursor; "
                                   "stopping instead of looping over the same page")
            seen.add(cursor)

    async def get_product(self, sku: str) -> Any:
        return await self.call("get_product", sku=sku)

    async def get_order(self, order_id: str) -> Any:
        return await self.call("get_order", order_id=order_id)

    async def list_categories(self) -> Any:
        return (await self.call("list_categories"))["categories"]

    async def get_policy(self) -> Any:
        return await self.call("get_policy")

    async def propose(self, mission_id: str, sku: str | None = None, qty: int | None = None,
                      *, items: list[dict[str, Any]] | None = None, justification: str | None = None) -> Any:
        extra = {} if justification is None else {"justification": justification}
        return await self.call("propose_purchase", mission_id=mission_id, items=_basket(sku, qty, items),
                               **extra)

    async def place(self, approval_id: str) -> Any:
        return await self.call("place_order", approval_id=approval_id)

    async def orders(self, mission_id: str | None = None) -> Any:
        args = {} if mission_id is None else {"mission_id": mission_id}
        return (await self.call("list_orders", **args))["orders"]

    async def audit(self) -> Any:
        return await self.call("verify_audit_log")

    async def search_page(self, query: str = "", cursor: str | None = None, *,
                          category: str | None = None, max_price_inr: float | None = None,
                          max_results: int | None = None) -> Any:
        args: dict[str, object] = {"query": query}
        if cursor is not None:
            args["cursor"] = cursor
        if category is not None:
            args["category"] = category
        if max_price_inr is not None:
            args["max_price_inr"] = max_price_inr
        if max_results is not None:
            args["max_results"] = max_results
        return await self.call("search_catalog", **args)



class Client:
    def __init__(self, token: str, url: str = DEFAULT_MCP_URL) -> None:
        _validate_endpoint(token, url)
        self.url = url
        self._token = token
        self._ids = itertools.count(1)
        self._send("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                  "clientInfo": {"name": "sellable-python", "version": "1"}})
        self._send("notifications/initialized", {}, notify=True)

    def _send(self, method: str, params: Any, notify: bool=False) -> Any:
        payload = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notify:
            payload["id"] = next(self._ids)
        req = Request(self.url, data=json.dumps(payload).encode(), headers={
            "Authorization": "Bearer " + self._token, "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream"})
        try:
            with build_opener(NoRedirect).open(req, timeout=DEFAULT_TIMEOUT) as r:
                if not 200 <= r.status < 300:
                    raise RuntimeError(f"Merchant returned HTTP {r.status}")
                if notify:
                    return
                result = json.load(r)
        except HTTPError as exc:
            raise RuntimeError(f"Merchant returned HTTP {exc.code}") from None
        except URLError as exc:
            if isinstance(exc.reason, ConnectionRefusedError):
                raise _not_running(self.url) from exc
            raise
        except (ValueError, UnicodeDecodeError) as exc:
            raise RuntimeError("Invalid merchant response") from exc
        return _merchant_result(result, payload["id"])

    def call(self, name: str, **arguments: Any) -> dict[str, Any]:
        content: dict[str, Any] = self._send("tools/call", {"name": name, "arguments": arguments})["structuredContent"]
        return content

    def missions(self) -> Any:
        return self.call("list_missions")["missions"]

    def search_page(self, query: str = "", cursor: str | None = None, *,
                    category: str | None = None, max_price_inr: float | None = None,
                    max_results: int | None = None) -> Any:
        args: dict[str, object] = {"query": query}
        if cursor is not None:
            args["cursor"] = cursor
        if category is not None:
            args["category"] = category
        if max_price_inr is not None:
            args["max_price_inr"] = max_price_inr
        if max_results is not None:
            args["max_results"] = max_results
        return self.call("search_catalog", **args)

    def search(self, query: str = "", cursor: str | None = None, *,
               category: str | None = None, max_price_inr: float | None = None,
               max_results: int | None = None) -> Any:
        page = self.search_page(query, cursor, category=category,
                                max_price_inr=max_price_inr, max_results=max_results)
        return page["results"]

    def iter_products(self, query: str = "", *,
                      category: str | None = None, max_price_inr: float | None = None,
                      max_results: int | None = None) -> collections.abc.Iterator[dict[str, Any]]:
        """Yield every matching product, fetching each page only as it is needed.

        The same query and filters are sent with every page. Iteration stops
        after the last page, and breaking out early makes no further request:

            for product in client.iter_products("notebook", max_results=2):
                print(product["sku"])

        Raises RuntimeError if the merchant repeats a cursor, rather than
        looping over the same page forever.
        """
        cursor: str | None = None
        seen: set[str] = set()
        while True:
            page = self.search_page(query, cursor, category=category,
                                    max_price_inr=max_price_inr, max_results=max_results)
            yield from page["results"]
            cursor = page.get("next_cursor")
            if not cursor:
                return
            if cursor in seen:
                raise RuntimeError("Merchant returned a repeated search cursor; "
                                   "stopping instead of looping over the same page")
            seen.add(cursor)

    def get_product(self, sku: str) -> Any:
        return self.call("get_product", sku=sku)

    def get_order(self, order_id: str) -> Any:
        return self.call("get_order", order_id=order_id)

    def list_categories(self) -> Any:
        return self.call("list_categories")["categories"]

    def get_policy(self) -> Any:
        return self.call("get_policy")

    def propose(self, mission_id: str, sku: str | None = None, qty: int | None = None,
                *, items: list[dict[str, Any]] | None = None, justification: str | None = None) -> Any:
        extra = {} if justification is None else {"justification": justification}
        return self.call("propose_purchase", mission_id=mission_id, items=_basket(sku, qty, items),
                         **extra)

    def place(self, approval_id: str) -> Any:
        return self.call("place_order", approval_id=approval_id)

    def orders(self, mission_id: str | None = None) -> Any:
        args = {} if mission_id is None else {"mission_id": mission_id}
        return self.call("list_orders", **args)["orders"]

    def audit(self) -> Any:
        return self.call("verify_audit_log")


def _basket(sku: str | None, qty: int | None, items: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    if items is not None:
        if sku is not None or qty is not None:
            raise TypeError("Pass either items or sku and qty, not both")
        return items
    if sku is None or qty is None:
        raise TypeError("Pass items or both sku and qty")
    return [{"sku": sku, "qty": qty}]
