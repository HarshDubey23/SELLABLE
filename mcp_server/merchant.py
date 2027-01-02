"""Single-merchant, loopback-only approval service. Run in its own process."""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import sqlite3
import sys
import time
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from apps.api.gateway.currency import currency_minor_digits, format_money, is_valid_currency
from mcp_server import server, sources, store
from mcp_server._http import ThreadingHTTPServer, discard_body
from mcp_server.http_server import parse_protocol_version, unsupported_protocol_version_error


@contextmanager
def transaction():
    with closing(sqlite3.connect(store.home() / "merchant.sqlite3", timeout=10)) as db:
        db.execute("BEGIN IMMEDIATE")
        token = store.database.set(db)
        try:
            yield db
            db.commit()
        finally:
            store.database.reset(token)


_SNAPSHOT_ERROR = "Snapshot or policy changed, or state missing. Use a new private data directory."


def _catalog_currency(catalog):
    """Return the validated single currency code for a catalog (omitted means INR)."""
    currencies = set()
    for sku, product in catalog.items():
        if not isinstance(product, dict):
            raise ValueError(f"SKU {sku!r} must be a mapping")
        raw = product.get("currency", "INR")
        if not is_valid_currency(raw):
            raise ValueError(f"SKU {sku!r} has unsupported currency {raw!r}")
        currencies.add(raw)
    if len(currencies) > 1:
        joined = ", ".join(sorted(currencies))
        raise ValueError(f"catalog mixes currencies ({joined}); all products must share one currency")
    return next(iter(currencies), "INR")


def _snapshot_changes(previous, current):
    old, old_budget, old_allowed, old_forbidden, old_hours = previous
    new, budget, allowed, forbidden, hours = current
    changes = []

    def catalog_label(catalog):
        codes = {
            p.get("currency", "INR")
            for p in catalog.values()
            if isinstance(p, dict) and is_valid_currency(p.get("currency", "INR"))
        }
        return next(iter(codes)) if len(codes) == 1 else "INR"

    old_currency = catalog_label(old)
    new_currency = catalog_label(new)

    def price(value, code):
        if type(value) is int and is_valid_currency(code):
            digits = currency_minor_digits(code)
            if digits == 0:
                return f"{code} {value}"
            whole, fraction = divmod(value, 10 ** digits)
            return f"{code} {whole}.{fraction:0{digits}d}"
        return repr(value)

    for sku in sorted(old.keys() - new.keys()):
        changes.append(f"Removed SKU {sku!r}")
    for sku in sorted(new.keys() - old.keys()):
        changes.append(f"Added SKU {sku!r}")
    for sku in sorted(old.keys() & new.keys()):
        before, after = old[sku], new[sku]
        if before == after:
            continue
        fields = []
        if before.get("price_paise") != after.get("price_paise") or before.get("currency", "INR") != after.get("currency", "INR"):
            before_cur = before.get("currency", "INR")
            after_cur = after.get("currency", "INR")
            fields.append(f"price {price(before.get('price_paise'), before_cur)} -> {price(after.get('price_paise'), after_cur)}")
        if before.get("stock") != after.get("stock"):
            fields.append(f"stock {before.get('stock')!r} -> {after.get('stock')!r}")
        if before.get("category") != after.get("category"):
            fields.append(f"category {before.get('category')!r} -> {after.get('category')!r}")
        if before.get("name") != after.get("name"):
            fields.append("name changed")
        if not fields:
            fields.append("other product fields changed")
        changes.append(f"SKU {sku!r}: " + "; ".join(fields))
    if old_budget != budget or old_currency != new_currency:
        changes.append(f"budget {old_currency} {old_budget} -> {new_currency} {budget}")
    if old_allowed != allowed:
        changes.append(f"allowed categories {old_allowed!r} -> {allowed!r}")
    if old_forbidden != forbidden:
        changes.append(f"forbidden categories {old_forbidden!r} -> {forbidden!r}")
    if old_hours != hours:
        changes.append(f"hours {old_hours} -> {hours}")
    return changes


def _snapshot_error(saved_hash, saved_config, config):
    # The saved configuration is only evidence for a diagnostic, never authority.
    if not isinstance(saved_config, str) or hashlib.sha256(saved_config.encode()).hexdigest() != saved_hash:
        return _SNAPSHOT_ERROR
    try:
        changes = _snapshot_changes(json.loads(saved_config), json.loads(config))
    except (ValueError, TypeError, AttributeError, KeyError, RecursionError):
        return _SNAPSHOT_ERROR
    if not changes:
        return _SNAPSHOT_ERROR
    lines = changes[:10]
    if len(changes) > 10:
        lines.append(f"and {len(changes) - 10} more")
    return "Snapshot or policy changed. Use a new private data directory.\n" + "\n".join(lines)


def initialize(products, budget, allowed, forbidden, hours, *, now=None):
    initialize_store(products, budget, allowed, forbidden, hours, now=now)
    server.CATALOG = products


def initialize_store(products, budget, allowed, forbidden, hours, *, now=None):
    """Prepare the snapshot without changing the process catalog during replay."""
    categories = {p["category"] for p in products.values()}
    if not products:
        raise ValueError("catalog is empty: no products")
    currency = _catalog_currency(products)
    signed_currency = None if currency == "INR" else currency
    scale = 10 ** currency_minor_digits(currency)
    store.validate_mission_bounds(budget, hours)
    if not allowed:
        raise ValueError("at least one --allow category is required")
    by_casefold = {category.casefold(): category for category in sorted(categories)}

    def normalize(names):
        resolved = []
        for raw in names:
            name = raw.strip()
            if not name or name.casefold() not in by_casefold:
                reason = f"unknown category {name}" if name else "blank category"
                raise ValueError(f"{reason}; the catalog has: {', '.join(sorted(categories))}")
            resolved.append(name if name in categories else by_casefold[name.casefold()])
        return list(dict.fromkeys(resolved))

    allowed = normalize(allowed)
    forbidden = normalize(forbidden)
    overlap = sorted(set(allowed) & set(forbidden))
    if overlap:
        raise ValueError(f"category {overlap[0]} is both allowed and forbidden")
    config = json.dumps([products, budget, sorted(allowed), sorted(forbidden), hours], sort_keys=True)
    fingerprint = hashlib.sha256(config.encode()).hexdigest()
    with transaction() as db:
        db.execute("CREATE TABLE IF NOT EXISTS records(kind TEXT,id TEXT,body TEXT,PRIMARY KEY(kind,id))")
        db.execute("CREATE TABLE IF NOT EXISTS audit(seq INTEGER PRIMARY KEY,body TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS snapshot(hash TEXT PRIMARY KEY, config TEXT)")
        columns = {row[1] for row in db.execute("PRAGMA table_info(snapshot)")}
        if "config" not in columns:
            db.execute("ALTER TABLE snapshot ADD COLUMN config TEXT")
        saved = db.execute("SELECT hash, config FROM snapshot").fetchone()
        if saved:
            missions = store.missions()
            if not store.key() or not missions:
                raise ValueError("Merchant state missing: signing key or mission. Use a new private data directory.")
            try:
                expires_at = max(int(mission["expires_at"]) for mission in missions.values())
            except (KeyError, TypeError, ValueError):
                raise ValueError(
                    "Merchant state missing: mission expiry. Use a new private data directory."
                ) from None
            if expires_at <= (time.time() if now is None else now):
                expired_at = datetime.fromtimestamp(expires_at, UTC).isoformat()
                raise ValueError(
                    f"Mission expired at {expired_at} ({expires_at}). "
                    "Use a new private data directory; restarting does not extend the signed mission."
                )
            if saved[0] != fingerprint:
                raise ValueError(_snapshot_error(saved[0], saved[1], config))
            store.audit_entries()
            if saved[1] is None:
                db.execute("UPDATE snapshot SET config = ? WHERE hash = ?", (config, fingerprint))
        else:
            db.execute("INSERT INTO snapshot(hash, config) VALUES(?, ?)", (fingerprint, config))
            store.new_mission(intent="Merchant review: " + ", ".join(allowed),
                              budget_paise=budget * scale, allowed=allowed, forbidden=forbidden,
                              hours=hours, currency=signed_currency)


def reviews():
    rows = []
    missions = store.missions()
    for aid, a in store.approvals().items():
        state = a.get("review", "PENDING")
        if a["used"]:
            state = "ORDERED"
        elif time.time() >= a["expires_at"] and state != "DENIED":
            state = "EXPIRED"
        currency = (missions.get(a["mission_id"]) or {}).get("currency") or "INR"
        items = [
            {
                "sku": s,
                "name": server.CATALOG[s]["name"],
                "qty": q,
                "unit_paise": server.CATALOG[s]["price_paise"],
                "line_paise": server.CATALOG[s]["price_paise"] * q,
                "formatted_unit": format_money(server.CATALOG[s]["price_paise"], currency),
                "formatted_line": format_money(server.CATALOG[s]["price_paise"] * q, currency),
            }
            for s, q in a["items"]
        ]
        rows.append(dict(id=aid, state=state, items=items, amount=a["amount_paise"],
                         currency=currency, minor_digits=currency_minor_digits(currency),
                         formatted_amount=format_money(a["amount_paise"], currency),
                         mission=a["mission_id"], expires=a["expires_at"]))
    return {"reviews": rows[::-1], "orders": list(store.orders().values()), "audit": store.verify_audit()}


class DecisionRefused(ValueError):
    """A refused decision. Its message is fixed text, written to be shown to the shop owner."""


def decide(aid, decision):
    if decision not in ("APPROVED", "DENIED"):
        raise DecisionRefused("The decision must be APPROVED or DENIED")
    records = store.approvals()
    rec = records.get(aid)
    if not rec:
        raise DecisionRefused("No purchase has this approval ID")
    if rec["used"]:
        raise DecisionRefused("This purchase was already ordered")
    if rec.get("review"):
        raise DecisionRefused("This purchase was already approved" if rec["review"] == "APPROVED"
                              else "This purchase was already denied")
    if time.time() >= rec["expires_at"]:
        raise DecisionRefused("This purchase expired before it was decided")
    rec["review"] = decision
    store.save_approvals(records)
    store.append_audit({"type": "HUMAN_REVIEW", "approval_id": aid,
                        "decision": decision, "proposal_hash": rec["proposal_hash"]})
    return {"state": decision}


class Handler(BaseHTTPRequestHandler):
    def parse_request(self) -> bool:
        if not super().parse_request():
            return False
        self._body_pending = self.command == "POST"
        # Use the same paths as the existing GET and POST handlers.
        allowed: tuple[str, ...]
        if self.path == "/":
            allowed = ("GET",)
        elif self.path in ("/mcp", "/reviews", "/decide"):
            allowed = ("POST",)
        else:
            allowed = ()
        if self.command in allowed or (not allowed and self.command in ("GET", "POST")):
            return True
        if not self.allowed():
            self.reply(403, {"error": "origin or host not allowed"})
        elif allowed:
            message = "Use POST for /mcp" if self.path == "/mcp" and self.command == "GET" else "Method not allowed"
            self.reply(405, {"error": message}, headers={"Allow": ", ".join(allowed)})
        else:
            self.reply(404, {"error": "Not found"})
        return False

    def log_message(self, *args):
        pass

    def reply(self, code, value=None, html=False, *, headers=None):
        body = value if html else b"" if value is None else json.dumps(value).encode()
        if self._body_pending:
            discard_body(self)
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8" if html else "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; connect-src 'self'; "
                         "style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'")
        self.send_header("Content-Length", str(len(body)))
        for name, header_value in (headers or {}).items():
            self.send_header(name, header_value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def allowed(self):
        address = f"127.0.0.1:{self.server.server_port}"
        return self.headers.get("Host") == address and self.headers.get("Origin") in (None, "http://" + address)

    def do_GET(self):
        is_review_page = self.path.partition("?")[0] == "/"
        if not self.allowed():
            if is_review_page:
                hint = f"Open http://127.0.0.1:{self.server.server_port}/\n".encode()
                return self.reply(403, hint, True)
            return self.reply(403)
        if is_review_page:
            return self.reply(200, Path(__file__).with_name("review.html").read_bytes(), True)
        self.reply(404)

    def do_POST(self):
        if not self.allowed():
            return self.reply(403)
        if self.path not in ("/mcp", "/reviews", "/decide"):
            return self.reply(404)
        key = self.server.agent if self.path == "/mcp" else self.server.operator
        if not hmac.compare_digest(self.headers.get("Authorization", "").encode(), ("Bearer " + key).encode()):
            return self.reply(401, {"error": "Invalid or missing bearer token"},
                              headers={"WWW-Authenticate": "Bearer"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self.reply(400, {"error": "Invalid Content-Length"})
        if size <= 0:
            return self.reply(400, {"error": "Invalid or missing Content-Length"})
        if size > 65536:
            return self.reply(413, {"error": "Request body size exceeds 64 KB"})
        if self.headers.get_content_type() != "application/json":
            return self.reply(400, {"error": "Content-Type must be application/json"})
        try:
            data = self.rfile.read(size)
            self._body_pending = False
            msg = json.loads(data)
        except UnicodeDecodeError:
            return self.reply(400, {"error": "Invalid UTF-8"})
        except (ValueError, RecursionError):
            return self.reply(400, {"error": "Invalid JSON"})
        if not isinstance(msg, dict):
            return self.reply(400, {"error": "Expected one JSON object"})
        if self.path == "/mcp":
            version, _ = parse_protocol_version(self.headers)
            if version is None:
                return self.reply(400, unsupported_protocol_version_error())
        else:
            version = None
        if self.path == "/decide":
            for field in ("id", "decision"):
                if field not in msg:
                    return self.reply(400, {"error": f"Missing required field: {field}"})
        try:
            # Handler threads do not inherit the startup context.
            home = getattr(self.server, "store_home", None) or store.home()
            with store.use_home(home), transaction():
                if self.path == "/reviews":
                    result = reviews()
                elif self.path == "/decide":
                    result = decide(msg["id"], msg["decision"])
                else:
                    # No sessions here: the client names its version on each request.
                    raw = server.handle_message(msg, version=version)
                    result = json.loads(raw) if raw else None
                    if result and result.get("result", {}).get("isError"):
                        store.database.get().rollback()
        except DecisionRefused as refusal:
            return self.reply(400, {"error": str(refusal)})
        except (KeyError, TypeError, ValueError, AttributeError):
            return self.reply(400, {"error": "Invalid, expired or already decided request"})
        except (OSError, sqlite3.Error):
            return self.reply(503, {"error": "Storage unavailable"})
        self.reply(202 if result is None else 200, result)


def _budget(value: str) -> int:
    """argparse type for --budget: whole rupees, optionally with ₹ and commas as in a CSV price."""
    try:
        return int(sources._parse_csv_price_inr(value.strip(), "--budget"))
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"--budget must be a whole amount in rupees such as 2000 or ₹2,000, got {value!r}") from None


def _run_check(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="sellable-merchant check",
        description="Validate a store import and list every problem without starting.",
    )
    parser.add_argument("source", choices=["csv", "shopify", "woo"], help="Catalog source to import.")
    parser.add_argument("location", help="CSV file path, Shopify shop domain, or WooCommerce site URL.")
    args = parser.parse_args(argv)
    errors: list[str] = []
    try:
        products = sources.load(args.source, args.location, errors=errors)
    except (ValueError, OSError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    for err in errors:
        print(f"ERROR: {err}", file=sys.stderr)
    categories = sorted({p["category"] for p in products.values()})
    cat_str = ", ".join(categories) if categories else "none"
    print(f"{len(products)} usable products; categories: {cat_str}")
    return 1 if errors else 0


def main():
    if sys.argv[1:2] == ["check"]:
        raise SystemExit(_run_check(sys.argv[2:]))
    parser = argparse.ArgumentParser(
        prog="sellable-merchant",
        description="Start the local merchant service with a catalog and mission policy.",
        epilog=(
            "Set distinct SELLABLE_AGENT_TOKEN and SELLABLE_REVIEW_TOKEN values "
            "(at least 32 ASCII characters each) for agent access and operator review, respectively."
        ),
    )
    parser.add_argument("source", choices=["csv", "shopify", "woo"], help="Catalog source to import.")
    parser.add_argument("location", help="CSV file path, Shopify shop domain, or WooCommerce site URL.")
    parser.add_argument("--data", type=Path, required=True, help="Directory for local merchant data.")
    parser.add_argument("--budget", type=_budget, required=True, help="Mission budget in whole INR.")
    parser.add_argument("--allow", action="append", required=True, help="Allowed catalog category (repeatable).")
    parser.add_argument("--forbid", action="append", default=[], help="Forbidden catalog category (repeatable).")
    parser.add_argument("--hours", type=int, default=24, help="Initial mission lifetime in hours (default: %(default)s).")
    parser.add_argument("--port", type=int, default=8795, help="Local HTTP port (default: %(default)s).")
    parser.add_argument("--version", action="version", help="print the installed version and exit",
                        version=f"%(prog)s {server.SERVER_INFO['version']}")
    args = parser.parse_args()
    agent = os.environ.get("SELLABLE_AGENT_TOKEN", "")
    operator = os.environ.get("SELLABLE_REVIEW_TOKEN", "")
    if not agent.isascii() or not operator.isascii() or min(len(agent), len(operator)) < 32 or agent == operator:
        parser.error("Set distinct SELLABLE_AGENT_TOKEN and SELLABLE_REVIEW_TOKEN (32+ ASCII characters)")
    try:
        if args.data.exists() and not args.data.is_dir():
            raise ValueError(f"--data must be a folder, but {args.data} is a file")
        args.data.mkdir(parents=True, exist_ok=True, mode=0o700)
        home = args.data.resolve()
        products = sources.load(args.source, args.location)
    except (ValueError, OSError) as error:
        parser.error(str(error))
    try:
        http = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    except (OSError , OverflowError ) as error:
        parser.error(f"cannot listen on 127.0.0.1:{args.port}: {getattr(error, 'strerror', None) or error}")
    with http:
        http.agent, http.operator = agent, operator
        http.store_home = home
        try:
            with store.use_home(home):
                initialize(products, args.budget, args.allow, args.forbid, args.hours)
        except ValueError as error:
            parser.error(str(error))
        print(f"Review at http://127.0.0.1:{http.server_port}/ | {len(products)} products", flush=True)
        http.serve_forever()


if __name__ == "__main__":
    main()
