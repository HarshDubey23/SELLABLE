"""SELLABLE as a remote MCP server (Streamable HTTP), standard library only.

    sellable-mcp serve --http --port 8765              # private: your missions, needs a token
    sellable-mcp serve --http --sandbox --port 8765    # public demo: every session gets its own
                                                        # throwaway store and a signed demo mission

Transport: MCP Streamable HTTP. Clients POST JSON-RPC to /mcp and get JSON back; the server
returns an Mcp-Session-Id on initialize and expects it on every later request. There is no
server-to-client stream (GET /mcp answers 405), which the spec allows.

Sandbox mode keeps SELLABLE's invariant: the agent still cannot create a mission or name a
price. The *person* configuring the client chooses the demo mission through the URL
(/mcp?budget=2000&category=books&forbid=electronics), and the server signs it with a key that
belongs to that session alone. Payments are always simulated.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse, urlsplit

from apps.api.products import CATALOG
from mcp_server import server as core
from mcp_server import store
from mcp_server._http import ThreadingHTTPServer, discard_body

SESSION_TTL_S = 2 * 3600
MAX_SESSIONS = 400
RATE_PER_MIN = 90
CHECKS_PER_MIN = 10         # each one makes about ten calls to somebody's store
MAX_BODY = 256 * 1024
LOCAL_ORIGIN = re.compile(r"https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?")
CATEGORIES = sorted({p["category"] for p in CATALOG.values()})

_lock = threading.Lock()          # session registry, timestamps and stats
_sessions: dict[str, dict[str, Any]] = {}
_hits: dict[str, list[float]] = {}
_hits_lock = threading.Lock()
_stats = {"sessions": 0, "proposals": 0, "rejected": 0, "orders": 0, "started": int(time.time())}


def _sign_demo_mission(home: Path, q: dict[str, list[str]]) -> dict[str, Any]:
    """Sign one mission for this session, the way `sellable-mcp mission new` would."""
    def ints(name: str, default: int, lo: int, hi: int) -> int:
        try:
            return max(lo, min(hi, int(float(q.get(name, [default])[0]))))
        except (ValueError, OverflowError):
            return default
    budget_inr = ints("budget", 2000, 100, 100000)
    hours = ints("hours", 2, 1, 24)
    by_casefold = {name.casefold(): name for name in CATEGORIES}
    # Normalize allowed categories: trim, case-fold, keep catalog spelling,
    # drop unknown values, preserving URL order (repeated values retained).
    allowed: list[str] = []
    for raw in q.get("category", ["books", "stationery"]):
        canonical = by_casefold.get(raw.strip().casefold())
        if canonical is not None:
            allowed.append(canonical)
    if not allowed:
        allowed = ["books"]
    # Normalize forbidden categories the same way. Distinguish an absent
    # forbid= parameter from a supplied one: an absent parameter keeps the
    # historical default list (electronics) with overlap filtering, while a
    # supplied value that yields no recognized category restores the default
    # electronics restriction WITHOUT overlap filtering, so an unrecognized
    # forbid can never relax the mission below the default.
    supplied_forbid = q.get("forbid")
    if supplied_forbid is None:
        recognized_forbid = ["electronics"]
        forbid = [c for c in recognized_forbid if c not in allowed]
    else:
        recognized_forbid = []
        for raw in supplied_forbid:
            canonical = by_casefold.get(raw.strip().casefold())
            if canonical is not None:
                recognized_forbid.append(canonical)
        if recognized_forbid:
            forbid = [c for c in recognized_forbid if c not in allowed]
        else:
            # No supplied forbid value was recognized: restore the default restriction.
            forbid = ["electronics"]
    intent = f"Sandbox: buy {', '.join(allowed)} items within ₹{budget_inr:,}"
    with store.use_home(home):
        return store.new_mission(intent=intent, budget_paise=budget_inr * 100, allowed=allowed,
                                 forbidden=forbid, hours=hours, by="sandbox-url")


def _gc() -> None:
    now = time.time()
    # Called under _lock. A worker must recheck membership before using the home.
    for sid, sess in list(_sessions.items()):
        if now - sess["seen"] > SESSION_TTL_S and not sess["lock"].locked():
            del _sessions[sid]
            if sess["sandbox"]:
                shutil.rmtree(sess["home"], ignore_errors=True)


@contextmanager
def _locked_session(sid: str) -> Iterator[dict[str, Any] | None]:
    with _lock:
        sess = _sessions.get(sid)
    if sess is None:
        yield None
        return
    # Never wait for another request while holding the registry lock. DELETE
    # or GC may have removed this session between lookup and acquisition.
    with sess["lock"]:
        with _lock:
            active = _sessions.get(sid) is sess
        yield sess if active else None


def _limited(ip: str, per_min: int = RATE_PER_MIN) -> bool:
    now = time.time()
    with _hits_lock:
        hits = [t for t in _hits.get(ip, []) if now - t < 60]
        hits.append(now)
        _hits[ip] = hits
        if len(_hits) > 5000:
            # Drop only clients idle for a full window; clearing everything
            # would let a burst of new addresses reset every active counter.
            for k in [k for k, v in _hits.items() if now - v[-1] >= 60]:
                del _hits[k]
        return len(hits) > per_min


def _client_ip(peer: str, forwarded: str, hops: int) -> str:
    """The address to rate-limit on.

    X-Forwarded-For is client-controlled except for the entries our own
    proxies appended, which are the rightmost `hops` ones. With no trusted
    proxy (hops=0) the header is ignored and the peer address is used.
    """
    parts = [p.strip() for p in forwarded.split(",") if p.strip()]
    if hops <= 0 or len(parts) < hops:
        return peer
    return parts[-hops]


def _trusted_proxy_hops() -> int:
    """How many proxies sit in front of the server. Unset or empty means none."""
    raw = (os.environ.get("SELLABLE_TRUSTED_PROXY_HOPS") or "").strip()
    if not raw:
        return 0
    try:
        hops = int(raw)
    except ValueError:
        hops = -1
    if hops < 0:
        # Silently reading "one" as 0 puts every visitor in one rate limit, so refuse it instead.
        raise SystemExit(
            f"SELLABLE_TRUSTED_PROXY_HOPS must be a whole number of proxies, not {raw!r}. "
            "Leave it unset, or set 0, 1, 2 and so on."
        )
    return hops


def _count(msg: dict[str, Any], resp: str | None) -> None:
    if msg.get("method") != "tools/call" or not resp:
        return
    params = msg.get("params")
    name = params.get("name") if isinstance(params, dict) else None
    out = (json.loads(resp).get("result") or {}).get("structuredContent") or {}
    if name == "propose_purchase":
        _stats["proposals"] += 1
        if out.get("decision") == "REJECT":
            _stats["rejected"] += 1
    if name == "place_order" and out.get("status") == "PAID":
        _stats["orders"] += 1


def parse_protocol_version(headers: Any) -> tuple[str | None, bool]:
    """Return (version, explicit) for MCP-Protocol-Version, or (None, True) when invalid."""
    values = headers.get_all("MCP-Protocol-Version", [])
    if not values:
        return "2025-03-26", False
    if len(values) > 1:
        return None, True
    version = values[0].strip()
    if version not in core.SUPPORTED_VERSIONS:
        return None, True
    return version, True


def unsupported_protocol_version_error() -> dict[str, str]:
    supported = ", ".join(core.SUPPORTED_VERSIONS)
    return {"error": f"unsupported MCP-Protocol-Version; supported: {supported}"}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = f"sellable-mcp/{core.SERVER_INFO['version']}"
    sandbox = False
    token = ""
    private_home: Path | None = None
    origins: tuple[str, ...] = ()  # empty: only pages served from this machine

    # ---- helpers ----
    def parse_request(self) -> bool:
        if not super().parse_request():
            return False
        # A handler can serve multiple requests. Only reuse it after consuming the body.
        self._body_pending = self.headers.get("Content-Length", "0") != "0"
        if "Transfer-Encoding" in self.headers or len(self.headers.get_all("Content-Length", [])) > 1:
            self.send_error(400, "Unsupported request framing")
            return False
        # Deployment adapters may rewrite a request to its actual route.
        self.path = self._request_path()
        # OPTIONS is an existing CORS preflight, including on unknown paths.
        # Keep supported methods on their original dispatch path.
        if self.command == "OPTIONS":
            return True
        path = urlparse(self.path).path
        allowed = self._methods_for(path)
        if self.command in allowed:
            return True
        if not allowed and self.command in ("GET", "HEAD", "POST", "DELETE"):
            return True  # Existing route handlers return their normal 404.
        self._reject_method(path, allowed)
        return False

    def _request_path(self) -> str:
        return self.path

    def _methods_for(self, path: str) -> tuple[str, ...]:
        if path in ("/", "/index.html", "/health", "/stats"):
            return ("GET", "HEAD", "OPTIONS")
        if path == "/mcp":
            return ("POST", "DELETE", "OPTIONS")
        if self.sandbox and path in ("/proof", "/check", "/storefront"):
            return ("POST", "OPTIONS")
        return ()

    def _reject_method(self, path: str, allowed: tuple[str, ...]) -> None:
        # Do not reveal which methods or paths exist to a blocked website.
        if self._allowed_origin() is None:
            return self._send(403, json.dumps({"error": "origin not allowed"}))
        if not self._authorized():
            return self._send(401, json.dumps({"error": "missing or wrong bearer token"}),
                              headers={"WWW-Authenticate": "Bearer"})
        if not allowed:
            return self._send(404, json.dumps({"error": "not found"}))
        message = ("this server does not open an SSE stream; POST JSON-RPC to /mcp"
                   if path == "/mcp" and self.command in ("GET", "HEAD") else "method not allowed")
        self._send(405, json.dumps({"error": message}), headers={"Allow": ", ".join(allowed)})

    def _read_body(self, length: int) -> bytes:
        data = self.rfile.read(length)
        self._body_pending = len(data) != length
        return data

    def _ip(self) -> str:
        return _client_ip(self.client_address[0], self.headers.get("X-Forwarded-For", ""),
                          _trusted_proxy_hops())

    def _send(self, code: int, body: bytes | str = b"", ctype: str = "application/json",
              headers: dict[str, str] | None = None) -> None:
        data = body.encode("utf-8") if isinstance(body, str) else body
        if self._body_pending:
            discard_body(self)
        self.send_response(code)
        if self._body_pending:
            self.send_header("Connection", "close")
        self.send_header("Content-Type", ctype)
        if code not in (204, 304):  # RFC 9110 forbids Content-Length/body on 204 and body on 304.
            self.send_header("Content-Length", str(len(data)))
        self.send_header("Access-Control-Allow-Origin", self._allowed_origin() or "null")
        self.send_header("Access-Control-Expose-Headers", "Mcp-Session-Id")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD" and code not in (204, 304):
            self.wfile.write(data)

    def _allowed_origin(self) -> str | None:
        origin = self.headers.get("Origin")
        if not origin:
            return "*"
        if "*" in self.origins or origin in self.origins or not self.origins and LOCAL_ORIGIN.fullmatch(origin):
            return origin
        return None

    def _authorized(self) -> bool:
        if self.sandbox or not self.token:
            return True
        auth = self.headers.get("Authorization", "")
        # Bytes, because compare_digest raises on a str with non-ASCII characters.
        return secrets.compare_digest(auth.encode(), f"Bearer {self.token}".encode())

    def _protocol_version(self) -> tuple[str | None, bool]:
        """Return (version, explicit) for MCP-Protocol-Version, or (None, True) when invalid."""
        return parse_protocol_version(self.headers)

    def _reject_protocol_version(self, version: str | None, explicit: bool,
                                 session: dict[str, Any] | None = None) -> bool:
        """Send 400 and return True if MCP-Protocol-Version is invalid or mismatches the session."""
        if version is None:
            self._send(400, json.dumps(unsupported_protocol_version_error()))
            return True
        negotiated = session.get("protocol_version") if session else None
        if explicit and negotiated and version != negotiated:
            self._send(400, json.dumps({
                "error": f"MCP-Protocol-Version {version} does not match session version {negotiated}",
            }))
            return True
        return False

    def log_message(self, fmt: str, *args: Any) -> None:  # keep logs short and free of bodies
        if os.environ.get("SELLABLE_MCP_QUIET") != "1":
            super().log_message(fmt, *args)

    # ---- routes ----
    def do_OPTIONS(self) -> None:
        self._send(204, b"", headers={
            "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type, Authorization, Mcp-Session-Id, "
                                            "Mcp-Protocol-Version, Accept",
            "Access-Control-Max-Age": "600"})

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/health":
            return self._send(200, json.dumps({"ok": True, "sandbox": self.sandbox}))
        if path == "/stats":
            with _lock:
                stats = {**_stats, "active_sessions": len(_sessions)}
            return self._send(200, json.dumps(stats))
        if path in ("/", "/index.html"):
            raw, gz, etag = _landing_payload(self.headers.get("Host", "localhost"), self.sandbox)
            headers = {
                "ETag": etag,
                "Cache-Control": "no-cache",
                "Vary": "Accept-Encoding",
            }
            if _etag_matches(self.headers.get("If-None-Match", ""), etag):
                return self._send(304, b"", "text/html; charset=utf-8", headers=headers)
            if _accepts_gzip(self.headers.get("Accept-Encoding", "")):
                return self._send(200, gz, "text/html; charset=utf-8",
                                  headers={**headers, "Content-Encoding": "gzip"})
            return self._send(200, raw, "text/html; charset=utf-8", headers=headers)
        self._send(404, json.dumps({"error": "not found"}))

    def do_DELETE(self) -> None:
        if urlparse(self.path).path != "/mcp":
            return self._send(404, json.dumps({"error": "not found"}))
        proto, explicit = self._protocol_version()
        if self._reject_protocol_version(proto, explicit):
            return
        sid = self.headers.get("Mcp-Session-Id", "")
        with _locked_session(sid) as sess:
            if sess is not None:
                if self._reject_protocol_version(proto, explicit, sess):
                    return
                with _lock:
                    del _sessions[sid]
                if sess["sandbox"]:
                    shutil.rmtree(sess["home"], ignore_errors=True)
        self._send(204 if sess else 404, b"")

    def do_POST(self) -> None:
        url = urlparse(self.path)
        if url.path in ("/storefront", "/check") and self.sandbox:
            if self._allowed_origin() is None:
                return self._send(403, json.dumps({"error": "origin not allowed"}))
            if _limited(self._ip()) or url.path == "/check" and _limited("check " + self._ip(), CHECKS_PER_MIN):
                return self._send(429, json.dumps({"error": "Wait a minute before trying again."}),
                                  headers={"Retry-After": "60"})
            from mcp_server.check import CannotCheck, check_public
            from mcp_server.storefront import StoreUnavailable, lookup

            length = self.headers.get("Content-Length", "")
            if (not length.isascii() or not length.isdigit() or len(length) > 4
                    or not 1 <= int(length) <= 2048 or self.headers.get_content_type() != "application/json"):
                return self._send(400, json.dumps({"error": "Expected a small JSON request."}))
            try:
                run = lookup if url.path == "/storefront" else check_public
                result = run(json.loads(self._read_body(int(length))))
            except CannotCheck as exc:
                return self._send(422, json.dumps({"error": f"{exc}."}))
            except (json.JSONDecodeError, UnicodeError, RecursionError):
                return self._send(400, json.dumps({"error": "Invalid JSON."}))
            except ValueError as exc:
                return self._send(400, json.dumps({"error": str(exc)}))
            except (StoreUnavailable, KeyError, TypeError, AttributeError):
                return self._send(502, json.dumps({"error": "Store unavailable. Try again shortly."}))
            return self._send(200, json.dumps(result), headers={"Cache-Control": "no-store"})
        if url.path == "/proof" and self.sandbox:
            if self._allowed_origin() is None:
                return self._send(403, json.dumps({"error": "origin not allowed"}))
            if _limited(self._ip()):
                return self._send(429, json.dumps({"error": "try again later"}),
                                  headers={"Retry-After": "60"})
            from mcp_server.proof import check
            qty = self.headers.get("X-Book-Count", "6")
            if qty not in {"1", "2", "3", "4", "5", "6"}:
                return self._send(400, json.dumps({"error": "Expected 1–6 books"}))
            result = check(int(qty))
            return self._send(200, json.dumps(result))
        if url.path != "/mcp":
            return self._send(404, json.dumps({"error": "not found"}))
        if self._allowed_origin() is None:
            return self._send(403, json.dumps({"error": "origin not allowed"}))
        if not self._authorized():
            return self._send(401, json.dumps({"error": "missing or wrong bearer token"}),
                              headers={"WWW-Authenticate": "Bearer"})
        if _limited(self._ip()):
            return self._send(429, json.dumps({"error": "slow down: too many requests"}),
                              headers={"Retry-After": "30"})
        proto, explicit = self._protocol_version()
        if self._reject_protocol_version(proto, explicit):
            return
        try:
            body_length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._send(400, json.dumps({"error": "bad body size"}))
        if body_length <= 0 or body_length > MAX_BODY:
            return self._send(413 if body_length > MAX_BODY else 400, json.dumps({"error": "bad body size"}))
        try:
            payload = json.loads(self._read_body(body_length))
        except (ValueError, RecursionError):  # bad JSON, bad UTF-8 or a number with too many digits
            return self._send(400, core._error(None, -32700, "parse error"))

        batch = payload if isinstance(payload, list) else [payload]
        if not batch or not all(isinstance(m, dict) for m in batch):
            return self._send(400, core._error(None, -32600, "invalid request"))
        is_init = any(m.get("method") == "initialize" for m in batch)
        sid = self.headers.get("Mcp-Session-Id", "")
        headers: dict[str, str] = {}

        with _lock:
            _gc()
            if is_init:
                if len(_sessions) >= MAX_SESSIONS:
                    return self._send(503, json.dumps({"error": "too many sessions, try again soon"}),
                                      headers={"Retry-After": "60"})
                sid = secrets.token_urlsafe(18)
                home = Path(tempfile.mkdtemp(prefix="sbx_", dir=_root())) if self.sandbox else (self.private_home or _private_home())
                if self.sandbox:
                    try:
                        _sign_demo_mission(home, parse_qs(url.query))
                    except Exception:
                        shutil.rmtree(home, ignore_errors=True)
                        raise
                _sessions[sid] = {"home": str(home), "seen": time.time(), "created": time.time(),
                                  "sandbox": self.sandbox, "lock": threading.Lock()}
                _stats["sessions"] += 1
                headers["Mcp-Session-Id"] = sid

        with _locked_session(sid) as sess:
            if sess is None:
                return self._send(404, json.dumps({"error": "unknown or expired session; initialize again"}))
            if not is_init and self._reject_protocol_version(proto, explicit, sess):
                return
            with _lock:
                sess["seen"] = time.time()
            with store.use_home(sess["home"]):
                replies = []
                for m in batch:
                    resp = core.handle_message(m, version=sess.get("protocol_version"))
                    with _lock:
                        _count(m, resp)
                    if resp is not None:
                        parsed = json.loads(resp)
                        replies.append(parsed)
                        if m.get("method") == "initialize" and isinstance(parsed.get("result"), dict):
                            negotiated = parsed["result"].get("protocolVersion")
                            if isinstance(negotiated, str):
                                sess["protocol_version"] = negotiated

        if not replies:  # only notifications or responses
            return self._send(202, b"", headers=headers)
        body = replies if isinstance(payload, list) else replies[0]
        self._send(200, json.dumps(body, ensure_ascii=False), headers=headers)


def _root() -> str:
    r = Path(os.environ.get("SELLABLE_SANDBOX_ROOT") or Path(tempfile.gettempdir()) / "sellable-sandbox")
    r.mkdir(parents=True, exist_ok=True)
    return str(r)


def _private_home() -> Path:
    return Path(os.environ.get("SELLABLE_PRIVATE_HOME") or store.home())


def _serves_plain_http(host: str) -> bool:
    """The server has no TLS on localhost or an IP literal, but a domain may sit behind a proxy."""
    try:
        name = urlsplit(f"//{host}").hostname or ""
        if name.lower() == "localhost":
            return True
        ipaddress.ip_address(name)
    except ValueError:
        return False
    return True


LANDING_CACHE_SIZE = 32


@lru_cache(maxsize=1)
def _landing_template() -> str:
    from mcp_server.check import ACCEPTED_COUNTRIES

    web = Path(__file__).with_name("web")
    page = (web.parent / "landing.html").read_text(encoding="utf-8")
    style = (web / "site.css").read_text(encoding="utf-8")
    for font in ("anton", "dm"):
        encoded = base64.b64encode((web / (font + ".woff2")).read_bytes()).decode("ascii")
        style = style.replace("{{" + font + "}}", encoded)
    style += (web / "cart.css").read_text(encoding="utf-8")
    page = page.replace("{{CART}}", (web / "cart.html").read_text(encoding="utf-8"))
    page = page.replace("{{VERSION}}", core.SERVER_INFO["version"])
    script = (web / "sandbox.js").read_text(encoding="utf-8")
    script = script.replace("{{CART_JS}}", (web / "cart.js").read_text(encoding="utf-8"))
    script = script.replace("{{GAME}}", (web / "game.js").read_text(encoding="utf-8"))
    style += (web / "studio.css").read_text(encoding="utf-8")
    page = page.replace("{{STUDIO}}", (web / "studio.html").read_text(encoding="utf-8"))
    page = page.replace("{{CHECK}}", (web / "check.html").read_text(encoding="utf-8"))
    style += (web / "check.css").read_text(encoding="utf-8")
    check_js = (web / "check.js").read_text(encoding="utf-8")
    script += "\n" + check_js.replace("{{COUNTRIES}}", " ".join(sorted(ACCEPTED_COUNTRIES)))
    page = page.replace("{{SHOP}}", (web / "shop.html").read_text(encoding="utf-8"))
    style += (web / "shop.css").read_text(encoding="utf-8")
    script += "\n" + (web / "shop.js").read_text(encoding="utf-8")
    for asset in ("watch", "audio", "books", "parcels", "warehouse"):
        image = base64.b64encode((web / (asset + ".webp")).read_bytes()).decode("ascii")
        style = style.replace("{{" + asset + "}}", image)
    buyer = json.dumps((web / "buyer.py.txt").read_text(encoding="utf-8")).replace("<", r"\u003c")
    studio = (web / "studio.js").read_text(encoding="utf-8").replace("{{BUYER_SOURCE}}", buyer)
    script = script.replace("{{STUDIO_JS}}", studio)
    return page.replace("{{STYLE}}", style).replace("{{SCRIPT}}", script)


def landing(host: str, sandbox: bool) -> str:
    scheme = "http" if _serves_plain_http(host) else "https"
    url = f"{scheme}://{host}/mcp"
    cfg = json.dumps({"mcpServers": {"sellable": {"url": url}}}, indent=2)
    mode = ("Public sandbox. Every connection gets its own signed ₹2,000 mission for books and "
            "stationery, with electronics forbidden. Payments are simulated; nothing is charged."
            if sandbox else "Private server. Requests need the bearer token the operator set.")
    return (_landing_template().replace("{{URL}}", url).replace("{{CFG}}", cfg.replace("<", "&lt;"))
            .replace("{{MODE}}", mode).replace("{{SANDBOX}}", "true" if sandbox else "false"))


@lru_cache(maxsize=LANDING_CACHE_SIZE)
def _landing_payload(host: str, sandbox: bool) -> tuple[bytes, bytes, str]:
    raw = landing(host, sandbox).encode("utf-8")
    gz = gzip.compress(raw, compresslevel=6, mtime=0)
    etag = f'W/"{hashlib.sha256(raw).hexdigest()[:16]}"'
    return raw, gz, etag


def _accepts_gzip(header: str) -> bool:
    """True when Accept-Encoding allows gzip with a positive quality value."""
    explicit: float | None = None
    wildcard: float | None = None
    for part in header.split(","):
        pieces = [p.strip() for p in part.split(";") if p.strip()]
        if not pieces:
            continue
        coding = pieces[0].lower()
        q = 1.0
        for param in pieces[1:]:
            if param.lower().startswith("q="):
                try:
                    q = float(param[2:].strip())
                except ValueError:
                    q = 0.0
        if coding in ("gzip", "x-gzip"):
            explicit = q if explicit is None else max(explicit, q)
        elif coding == "*":
            wildcard = q if wildcard is None else max(wildcard, q)
    if explicit is not None:
        return explicit > 0
    return wildcard is not None and wildcard > 0


def _etag_matches(if_none_match: str, etag: str) -> bool:
    """RFC 9110 weak comparison for If-None-Match against a single ETag."""
    if not if_none_match:
        return False
    target = etag.removeprefix("W/").strip()
    for raw_tag in if_none_match.split(","):
        candidate = raw_tag.strip()
        if candidate == "*":
            return True
        if candidate.removeprefix("W/").strip() == target:
            return True
    return False


class _IPv6ThreadingHTTPServer(ThreadingHTTPServer):
    address_family = socket.AF_INET6


def _is_loopback_host(host: str) -> bool:
    """True only for localhost and IPv4/IPv6 loopback literals; fail closed otherwise."""
    if host.lower() == "localhost":
        return True
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    return addr.is_loopback


def _is_ipv6_host(host: str) -> bool:
    try:
        return isinstance(ipaddress.ip_address(host), ipaddress.IPv6Address)
    except ValueError:
        return False


def _format_host(host: str) -> str:
    return f"[{host}]" if _is_ipv6_host(host) else host


def run(host: str = "127.0.0.1", port: int = 8765, sandbox: bool = False) -> None:
    _trusted_proxy_hops()  # refuse a bad value before the port is bound
    Handler.sandbox = sandbox
    Handler.private_home = _private_home()
    Handler.token = os.environ.get("SELLABLE_MCP_TOKEN", "")
    # Without a token, the Origin header is all that separates the user from any website they visit.
    default = "*" if sandbox or Handler.token else ""
    Handler.origins = tuple(o.strip() for o in os.environ.get("SELLABLE_ALLOWED_ORIGINS", default).split(",") if o.strip())
    if not sandbox and not _is_loopback_host(host):
        if len(Handler.token) < 32 or not Handler.token.isascii():
            raise SystemExit(
                "Refusing to expose your private missions without a valid token. "
                "Set SELLABLE_MCP_TOKEN (32+ ASCII characters; "
                "generate one with openssl rand -hex 24), "
                "bind to 127.0.0.1, or use --sandbox."
            )
    if sandbox:
        core.INSTRUCTIONS = (core.INSTRUCTIONS + " This is a public sandbox: the mission was signed "
                             "for this session by the person who configured the server URL, and "
                             "payments are simulated.")
    server_cls = _IPv6ThreadingHTTPServer if _is_ipv6_host(host) else ThreadingHTTPServer
    display_host = _format_host(host)
    try:
        httpd = server_cls((host, port), Handler)
    except (OSError, OverflowError) as error:
        raise SystemExit(f"cannot listen on {display_host}:{port}: {getattr(error, 'strerror', None) or error}")
    print(f"sellable-mcp: Streamable HTTP on http://{display_host}:{port}/mcp "
          f"({'sandbox' if sandbox else 'private'})", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
