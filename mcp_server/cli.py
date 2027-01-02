"""User-side CLI. This is the only place missions are created or revoked.

    sellable-mcp check <store> [--country US ...] [--query "..."] [--json | --markdown]   # shop a live store like an agent
    sellable-mcp mission new --budget 2000 --category books --category stationery \
                             [--max-item-price 800] [--confirm-over 1000] [--forbid electronics] \
                             [--hours 24] [--intent "..."]
    sellable-mcp mission new --from mission.json
    sellable-mcp mission list [--status active|expired|revoked|exhausted]
    sellable-mcp mission revoke <mission_id>
    sellable-mcp mission inspect <mission_id>
    sellable-mcp catalog search [--query "..."] [--category books] [--max-price 500] [--limit 8]
    sellable-mcp catalog get <sku>
    sellable-mcp catalog categories
    sellable-mcp orders [--mission <id>]
    sellable-mcp orders get <order_id>
    sellable-mcp audit verify
    sellable-mcp audit log [--limit 20] [--mission <id>]
    sellable-mcp config [--client claude|cursor|vscode|windsurf|gemini|codex|goose|zed|cline]   # MCP client config snippet
    sellable-mcp demo            # offline run: one proposal approved, one rejected, audit verified
    sellable-mcp --version       # prints the installed version
"""
from __future__ import annotations

import argparse
import json
import math
import os
import platform
import re
import shutil
import sys
import tempfile
import time
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from mcp_server import sources, store


def _search_limit(value: str) -> int:
    """argparse type for `catalog search --limit`: 1-25, never silently clamped."""
    try:
        n = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"--limit must be between 1 and 25, got {value!r}") from None
    if not 1 <= n <= 25:
        raise argparse.ArgumentTypeError(f"--limit must be between 1 and 25, got {n}")
    return n


def _audit_limit(value: str) -> int:
    """argparse type for `audit log --limit`: 0 means all; negatives are refused
    instead of quietly printing the whole log."""
    try:
        n = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"--limit must be 0 (all) or a positive number, got {value!r}") from None
    if n < 0:
        raise argparse.ArgumentTypeError(
            f"--limit must be 0 (all) or a positive number, got {n}")
    return n


def _rupees(option: str) -> Callable[[str], Decimal]:
    """argparse type for a signed amount: plain rupees (at most two decimals), or ₹ and commas grouped as in a CSV price."""
    def parse(value: str) -> Decimal:
        try:
            cleaned = sources._parse_csv_price_inr(value.strip(), option)
            # 26 digits plus 2 decimals fit Decimal's default 28-digit precision, so * 100 never rounds.
            if not re.fullmatch(r"[0-9]{1,26}(?:\.[0-9]{1,2})?", cleaned):
                raise ValueError("amount must be whole paise")
            amount = Decimal(cleaned)
            if not amount.is_finite():
                raise ValueError("amount must be finite")
            return amount
        except (ValueError, InvalidOperation):
            raise argparse.ArgumentTypeError(
                f"{option} must be an amount in rupees such as 2000 or ₹2,000, got {value!r}") from None
    return parse


def _max_price(value: str) -> float:
    """Parse a nonnegative catalog price in rupees, including formatted INR."""
    try:
        amount = float(sources._parse_csv_price_inr(value.strip(), "--max-price"))
        if not math.isfinite(amount) or amount < 0:
            raise ValueError("invalid maximum price")
        return amount
    except ValueError:
        raise argparse.ArgumentTypeError(
            "--max-price must be a non-negative number of rupees, such as 500 or \u20b91,299") from None


def _country_code(value: str) -> str:
    """argparse type for country codes: ignore pasted surrounding whitespace."""
    return value.strip().upper()


def _client_name(value: str) -> str:
    """argparse type for --client: the names are shown in lower case, but any case works."""
    return value.strip().lower()


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def _inspect(mission_id: str) -> dict | None:
    from mcp_server.server import _inr, _mission_status, _pending_paise
    rec = store.missions().get(mission_id)
    if rec is None:
        return None
    now = int(time.time())
    orders = [o for o in store.orders().values()
              if o["mission_id"] == mission_id and o.get("status") == "PAID"]
    apvs = {k: a for k, a in store.approvals().items() if a["mission_id"] == mission_id}
    spent = sum(o["amount_paise"] for o in orders)
    pending = _pending_paise(mission_id, now)
    budget = rec["budget_paise"]
    remaining = max(0, budget - spent - pending)  # same figure list_missions shows
    status = _mission_status(rec, remaining, now).upper()
    ccy = rec.get("currency")
    return {"mission_id": mission_id, "status": status,
            **({} if ccy is None else {"currency": ccy}), "budget_paise": budget,
            "budget_inr": _inr(budget, ccy), "spent_paise": spent,
            "committed_paise": spent + pending, "remaining_paise": remaining,
            "order_ids": [o["order_id"] for o in orders], "approval_ids": list(apvs)}


def _audit_status(body: dict) -> str | None:
    if body["type"] == "PROPOSAL":
        return body.get("rule_id") or body.get("decision")
    if body["type"] == "ORDER":
        return f"PAID {body['order_id']}"
    return {"MISSION_SIGNED": "SIGNED", "MISSION_REVOKED": "REVOKED"}.get(body["type"])


def _audit_rows(entries: list[dict], limit: int, mission: str | None) -> list[dict]:
    from mcp_server.server import _inr
    rows = []
    for e in entries:
        b = e["body"]
        if mission and b.get("mission_id") != mission:
            continue
        row = {"seq": b.get("seq"),
               "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(b.get("ts", 0))),
               "type": b["type"], "actor": b.get("by", "agent"),
               "mission_id": b.get("mission_id"), "status": _audit_status(b)}
        for field in ("amount_paise", "total_paise", "budget_paise"):
            if field in b:
                row["amount"] = _inr(b[field])
                break
        rows.append(row)
    return rows[-limit:] if limit > 0 else rows


def _client_config(client: str | None) -> dict:
    # A desktop client won't inherit the shell's activated virtual environment.
    entry = Path(sys.argv[0])
    if os.name == "nt" and entry.name.lower() == "sellable-mcp":
        entry = entry.with_suffix(".exe")
    if entry.name.lower() in {"sellable-mcp", "sellable-mcp.exe"} and entry.is_file():
        server: dict[str, Any] = {"command": str(entry.absolute()), "args": []}
    elif shutil.which("uvx"):
        server = {"command": "uvx", "args": ["sellable-mcp"]}
    else:
        # Installed with pip and no uv: a config that names uvx would fail to start in the
        # client, so point it at this interpreter, which already has the package.
        server = {"command": sys.executable, "args": ["-m", "mcp_server.server"]}
    if home := os.environ.get("SELLABLE_HOME"):
        server["env"] = {"SELLABLE_HOME": str(Path(home).expanduser().absolute())}
    if client == "vscode":  # VS Code's .vscode/mcp.json uses "servers" and an explicit type
        return {"servers": {"sellable": {"type": "stdio", **server}}}
    if client == "zed":
        return {"context_servers": {"sellable": server}}
    if client == "cline" and not server["args"]:
        del server["args"]
    return {"mcpServers": {"sellable": server}}


def main(argv: list[str]) -> int:
    try:
        return _run(argv)
    except (store.AuditError, store.StoreError) as exc:
        print(exc, file=sys.stderr)
        return 2


def _run(argv: list[str]) -> int:
    from mcp_server.server import SERVER_INFO  # single source of truth for the version
    ap = argparse.ArgumentParser(
        prog="sellable-mcp",
        description="Check whether AI agents can buy from a store, and test your own shopping agent safely.",
        epilog=(
            "check a live store:\n"
            "  sellable-mcp check www.allbirds.com   shop it like an agent, stop before checkout\n"
            "\n"
            "run the server:\n"
            "  sellable-mcp                          MCP over stdio, for desktop clients\n"
            "  sellable-mcp serve --http --sandbox   local browser demo on http://127.0.0.1:8765/\n"
            "\n"
            "first run:\n"
            "  sellable-mcp demo                     offline self-check, no keys or network\n"
            "  sellable-mcp mission new --budget 2000 --category books\n"
            "  sellable-mcp config --client cursor   print the client configuration"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--version", action="version", help="print the installed version and exit",
                    version=f"%(prog)s {SERVER_INFO['version']}")
    ap.add_argument("--catalog", metavar="FILE",
                    help="load products from a CSV file (place before the command, "
                         "or after 'mission new' or 'serve')")

    # Show the same summary in the parent listing and the command's own --help.
    # Every subparser, by its full prog, so a command can report a mistake against its
    # own usage line instead of the top-level one.
    parsers: dict[str, argparse.ArgumentParser] = {}

    def command(group, name, summary):
        parser = group.add_parser(name, help=summary, description=summary)
        parsers[parser.prog] = parser
        return parser

    sub = ap.add_subparsers(dest="cmd", required=True)
    ck = command(sub, "check", "shop a live store the way an AI agent does, and stop before checkout")
    ck.add_argument("store", help="store address, for example www.allbirds.com")
    ck.add_argument("--country", type=_country_code, action="append",
                    help="where the buyer is (two-letter code, default US, repeatable)")
    ck.add_argument("--query", default="", help="search words (default: whatever the store lists first)")
    ck.add_argument("--browser", action="store_true",
                    help="optionally verify the cart's checkout page with Playwright")
    output = ck.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="print the result as JSON")
    output.add_argument("--markdown", action="store_true", help="print the result as a Markdown table")
    missions = command(sub, "mission", "create and manage signed shopping missions")
    m = missions.add_subparsers(dest="action", required=True)
    new = command(m, "new", "sign a new mission with your local key")
    new.add_argument("--catalog", metavar="FILE", default=argparse.SUPPRESS,
                     help="load products from a CSV file before signing the mission")
    new.add_argument("--from", dest="mission_file", action="append",
                     help="sign a reviewed JSON mission file instead of using flags")
    new.add_argument("--budget", type=_rupees("--budget"), default=argparse.SUPPRESS,
                     help="budget in rupees (required without --from)")
    new.add_argument("--max-item-price", type=_rupees("--max-item-price"), default=argparse.SUPPRESS,
                     help="highest price of one unit in rupees (default: no cap)")
    new.add_argument("--confirm-over", type=_rupees("--confirm-over"), default=argparse.SUPPRESS,
                     help="ask you in your MCP client before placing a basket of this many rupees or "
                          "more; checked per basket, so several smaller baskets are not added up "
                          "(default: never ask)")
    new.add_argument("--category", action="append", default=argparse.SUPPRESS,
                     help="allowed category (repeatable, required without --from)")
    new.add_argument("--forbid", action="append", default=argparse.SUPPRESS, help="forbidden category (repeatable)")
    new.add_argument("--hours", type=float, default=argparse.SUPPRESS, help="mission lifetime in hours (default 24)")
    new.add_argument("--intent", default=argparse.SUPPRESS, help="describe what the mission should buy")
    new.add_argument("--currency", default=argparse.SUPPRESS,
                     help="uppercase ISO 4217 currency code (default: INR)")
    ls = command(m, "list", "list signed missions and their status")
    ls.add_argument("--status", choices=["active", "expired", "revoked", "exhausted"],
                    help="show only missions with this status (default: all)")
    rv = command(m, "revoke", "revoke a signed mission")
    rv.add_argument("mission_id", help="ID of the mission to revoke")
    inspect = command(m, "inspect", "show a mission and its spending history")
    inspect.add_argument("mission_id", help="ID of the mission to inspect")
    catalog = command(sub, "catalog", "browse the product catalog")
    c = catalog.add_subparsers(dest="action", required=True)
    command(c, "categories", "list categories and product counts")
    cs = command(c, "search", "find products by keyword or category")
    cs.add_argument("search_text", nargs="?", help="keywords to search for")
    cs.add_argument("--query", help="keywords to search for")
    cs.add_argument("--category", help="restrict results to one product category")
    cs.add_argument("--max-price", type=_max_price, help="maximum price in rupees, inclusive")
    cs.add_argument("--limit", type=_search_limit, default=8,
                    help="results to return, 1-25 (default 8)")
    cs.add_argument("--cursor", help="pagination cursor from next_cursor in a previous search")
    product = command(c, "get", "show details for one product")
    product.add_argument("sku", help="product code from a catalog search")
    orders = command(sub, "orders", "list simulated orders")
    orders.add_argument("--mission", type=str.strip,
                        help="return the list_orders JSON object for this mission instead of the full array")
    order = command(orders.add_subparsers(dest="action"), "get", "show one simulated order by ID")
    order.add_argument("order_id", type=str.strip, help="order ID from the orders list")
    audit = command(sub, "audit", "inspect the audit log and check its integrity")
    au = audit.add_subparsers(dest="action", required=True)
    command(au, "verify", "verify the audit log chain")
    al = command(au, "log", "show recent audit events, oldest first")
    al.add_argument("--limit", type=_audit_limit, default=20, help="last N events (default 20, 0 for all)")
    al.add_argument("--mission", type=str.strip, help="show only events for this mission ID")
    command(sub, "config", "print a client configuration snippet").add_argument(
        "--client", type=_client_name,
        choices=["claude", "cursor", "vscode", "windsurf", "gemini", "codex", "goose", "zed", "cline"],
        help="choose the target MCP client")
    command(sub, "demo", "offline run in a throwaway directory: two simulated proposals, "
            "one approved and one rejected, audit verified")
    doctor = command(sub, "doctor", "diagnose the local MCP installation")
    doctor.add_argument("--json", action="store_true", help="emit machine-readable check outcomes")
    a, extras = ap.parse_known_args(argv)
    if extras:
        if any(arg == "--catalog" or arg.startswith("--catalog=") for arg in extras):
            ap.error("--catalog must go before the command "
                     "(for example: sellable-mcp --catalog FILE catalog categories), "
                     "or after 'mission new' or 'serve'")
        ap.error(f"unrecognized arguments: {' '.join(extras)}")

    if a.cmd == "check":
        from mcp_server.check import CannotCheck, check, report, report_markdown
        countries = list(dict.fromkeys(a.country or ["US"]))
        several = len(countries) > 1
        results = []
        checked_ok = True
        cannot_check = False
        for country in countries:
            try:
                res = check(a.store, country, a.query, browser=a.browser)
                results.append(res)
                if not res["ok"]:
                    checked_ok = False
            except CannotCheck as exc:
                cannot_check = True
                print(f"Could not check{f' for {country}' if several else ''}: {exc}", file=sys.stderr)
                if a.json:
                    results.append({
                        "store": a.store,
                        "country": country,
                        "ok": False,
                        "error": str(exc),
                    })
        if a.json and several:
            _print(results)
        elif a.json and results:
            _print(results[0])
        elif results:
            print("\n\n".join(map(report_markdown if a.markdown else report, results)))
        if not checked_ok:
            return 1
        return 2 if cannot_check else 0
    if a.cmd == "demo":
        from mcp_server.demo import main as demo_main
        return demo_main()
    if a.cmd == "doctor":
        return _doctor(json_output=a.json)
    if a.cmd == "mission" and a.action == "new":
        mission_new = parsers[f"{ap.prog} mission new"]
        _mission_arguments(mission_new, a)
        return _new_mission(mission_new, a)
    with store.locked():
        return _local(ap, a)


def _doctor(*, json_output: bool = False) -> int:
    """Diagnose the local MCP installation. Read-only; never prints secrets."""
    import importlib.metadata

    checks: list[tuple[str, bool, str]] = []

    def record(name: str, ok: bool, message: str) -> None:
        checks.append((name, ok, message))

    # Check 1: Python version
    record("python_version", True, f"Python version: {platform.python_version()}")

    # Check 2: Package version
    version = None
    try:
        version = importlib.metadata.version("sellable-mcp")
    except importlib.metadata.PackageNotFoundError:
        try:
            from mcp_server.server import SERVER_INFO
            version = SERVER_INFO.get("version")
        except Exception:
            version = None
    except Exception:
        version = None
    if version:
        record("package_version", True, f"Package version: {version}")
    else:
        record("package_version", False, "Package version: unavailable")

    # Check 3: SELLABLE_HOME
    home = None
    home_ok = False
    try:
        home = store.home()
        home_ok = home.exists() and home.is_dir()
    except Exception:
        try:
            home = Path(os.environ.get("SELLABLE_HOME") or (Path.home() / ".sellable")).expanduser()
        except Exception:
            home = None
        home_ok = home is not None and home.exists() and home.is_dir()
    if home_ok and home is not None:
        record("sellable_home", True, f"SELLABLE_HOME: {home}")
        probe_path: Path | None = None
        writable = False
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                prefix=".doctor-write-probe-",
                dir=home,
                delete=False,
            ) as probe:
                probe_path = Path(probe.name)
                probe.write("probe")
            probe_path.unlink()
            probe_path = None
            writable = True
        except OSError:
            writable = False
        finally:
            if probe_path is not None:
                try:
                    probe_path.unlink(missing_ok=True)
                except OSError:
                    pass
        if writable:
            record("home_writable", True, "SELLABLE_HOME is writable")
        else:
            record("home_writable", False, "SELLABLE_HOME is not writable")
    else:
        record("sellable_home", False, f"SELLABLE_HOME: {home} (does not exist or is not a directory)")
        record("home_writable", False, "SELLABLE_HOME is not writable")

    # Check 4: Signing key (existence only, never contents)
    key, new_install = None, False
    try:
        key = store.key(create=False)
        # The first mission creates the key, so a new installation has none yet.
        new_install = key is None and not store.missions()
    except Exception:
        pass
    if key is not None:
        record("signing_key", True, "Signing key exists")
    elif new_install:
        record("signing_key", True, "Signing key: none yet, `sellable-mcp mission new` creates it")
    else:
        record("signing_key", False, "Signing key missing")

    # Check 5: Active missions
    try:
        from mcp_server.server import tool_list_missions

        missions = tool_list_missions().get("missions", [])
        active = sum(1 for m in missions if m.get("status") == "active")
        record("active_missions", True, f"Active missions: {active}")
    except Exception:
        record("active_missions", False, "Active missions: store damaged or unreadable")

    # Check 6: Audit verification
    try:
        report = store.verify_audit()
        if report.get("ok"):
            record("audit_verification", True, "Audit verification passed")
        else:
            record("audit_verification", False, "Audit verification failed")
    except Exception:
        record("audit_verification", False, "Audit verification failed")

    healthy = all(ok for _, ok, _ in checks)
    if json_output:
        # Only allowlisted names and booleans are serialized. The text
        # diagnostics can contain local paths; never include them in JSON.
        _print({"healthy": healthy, "checks": [
            {"name": name, "ok": ok} for name, ok, _ in checks
        ]})
    else:
        print("SELLABLE MCP Doctor")
        print("===================")
        print()
        for _, ok, message in checks:
            print(f"[{'PASS' if ok else 'FAIL'}] {message}")
        print()
        print("Overall status: HEALTHY" if healthy else "Overall status: UNHEALTHY")
    return 0 if healthy else 1


def _unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate key {key!r}")
        result[key] = value
    return result


def _mission_arguments(ap: argparse.ArgumentParser, a: argparse.Namespace) -> None:
    """Normalize either source into the existing user-side mission flags."""
    flags = ("budget", "category", "forbid", "hours", "intent", "max_item_price", "confirm_over", "currency")
    if a.mission_file is not None:
        path = a.mission_file[0]
        supplied = [f"--{name.replace('_', '-')}" for name in flags if hasattr(a, name)]
        if len(a.mission_file) != 1 or supplied:
            ap.error(f"--from {path!r} requires one file and cannot be mixed with mission flags"
                     + (f": {', '.join(supplied)}" if supplied else ""))
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8-sig"),
                              object_pairs_hook=_unique_json_object, parse_float=Decimal,
                              parse_constant=Decimal)
            if not isinstance(data, dict):
                raise ValueError("expected a JSON object")
            unknown = data.keys() - {"budget_inr", "categories", "forbid", "hours", "intent",
                                     "max_item_price_inr", "confirm_over_inr", "currency"}
            if unknown:
                raise ValueError(f"unknown key(s): {', '.join(map(repr, sorted(unknown)))}")
            missing = {"budget_inr", "categories"} - data.keys()
            if missing:
                raise ValueError(f"missing required key(s): {', '.join(sorted(missing))}")
            for key, flag in (("budget_inr", "budget"), ("max_item_price_inr", "max_item_price"),
                              ("confirm_over_inr", "confirm_over")):
                if key not in data:
                    continue
                amount = data[key]
                if type(amount) not in (int, Decimal) or not Decimal(amount).is_finite():
                    raise ValueError(f"{key} must be a finite JSON number in rupees")
                # Reuse the flag amount parser without a float conversion.
                setattr(a, flag, _rupees(key)(str(amount)))
            for key, required in (("categories", True), ("forbid", False)):
                values = data.get(key, [])
                if (not isinstance(values, list) or any(not isinstance(v, str) for v in values)
                        or (required and not values)):
                    raise ValueError(f"{key} must be {'a nonempty' if required else 'a'} list of strings")
                # JSON escapes may encode invalid UTF-8 surrogates.
                for value in values:
                    try:
                        value.encode("utf-8")
                    except UnicodeEncodeError:
                        raise ValueError(f"{key} must contain valid Unicode strings") from None
            a.category, a.forbid = data["categories"], data.get("forbid", [])
            hours = data.get("hours", 24)
            if type(hours) not in (int, Decimal) or not Decimal(hours).is_finite():
                raise ValueError("hours must be a finite JSON number")
            try:
                a.hours = float(hours)
            except OverflowError:
                raise ValueError("hours must be a finite JSON number") from None
            a.intent = data.get("intent", "")
            if not isinstance(a.intent, str):
                raise ValueError("intent must be a string")
            try:
                a.intent.encode("utf-8")
            except UnicodeEncodeError:
                raise ValueError("intent must contain valid Unicode") from None
            if "currency" in data:
                if not isinstance(data["currency"], str):
                    raise ValueError("currency must be an uppercase ISO 4217 string")
                a.currency = data["currency"]
        except (OSError, ValueError, InvalidOperation, OverflowError,
                RecursionError, argparse.ArgumentTypeError) as exc:
            ap.error(f"--from {path!r}: {exc}")
    else:
        missing_flags = [f"--{name}" for name in ("budget", "category") if not hasattr(a, name)]
        if missing_flags:
            ap.error(f"the following arguments are required: {', '.join(missing_flags)}")
    for name, default in (("forbid", []), ("hours", 24), ("intent", ""),
                          ("max_item_price", None), ("confirm_over", None), ("currency", None)):
        if not hasattr(a, name):
            setattr(a, name, default)


def _new_mission(ap: argparse.ArgumentParser, a: argparse.Namespace) -> int:
    def error(key: str, message: str) -> None:
        if a.mission_file is not None:
            ap.error(f"--from {a.mission_file[0]!r}: {key}: {message}")
        ap.error(message)

    from apps.api.gateway.currency import currency_minor_digits, is_valid_currency

    raw_currency = a.currency
    if raw_currency is not None:
        if not isinstance(raw_currency, str) or not is_valid_currency(raw_currency):
            error("currency", f"--currency must be a valid uppercase ISO 4217 code (got {raw_currency!r})")
    eff_currency = "INR" if raw_currency is None else raw_currency
    signed_currency = None if raw_currency in (None, "INR") else raw_currency
    digits = currency_minor_digits(eff_currency)
    scale = 10**digits

    # Refuse missions that could never buy anything instead of signing them.
    from apps.api.products import CATALOG
    known = sorted({p["category"] for p in CATALOG.values()})
    by_casefold = {k.casefold(): k for k in known}
    requested_categories = [c.strip() for c in a.category]
    requested_forbidden = [c.strip() for c in a.forbid]
    if "" in requested_categories:
        error("categories", "--category cannot be empty")
    if "" in requested_forbidden:
        error("forbid", "--forbid cannot be empty")
    unknown = sorted({c for c in (requested_categories + requested_forbidden)
                      if c.casefold() not in by_casefold})
    if unknown:
        # File-provided strings may contain terminal controls; keep flag diagnostics unchanged.
        displayed = map(repr, unknown) if a.mission_file is not None else unknown
        error("categories/forbid", f"unknown category {', '.join(displayed)}; choose from: {', '.join(known)}")
    categories = list(dict.fromkeys(by_casefold[c.casefold()] for c in requested_categories))
    forbidden = list(dict.fromkeys(by_casefold[c.casefold()] for c in requested_forbidden))
    overlap = [c for c in categories if c in set(forbidden)]
    if overlap:
        verb = "is" if len(overlap) == 1 else "are"
        error("categories/forbid", f"{', '.join(overlap)} {verb} both allowed and forbidden")
    for option, key, major in (("--budget", "budget_inr", a.budget),
                               ("--max-item-price", "max_item_price_inr", a.max_item_price),
                               ("--confirm-over", "confirm_over_inr", a.confirm_over)):
        if major is None:
            continue
        scaled = major * scale
        if scaled < 1:
            error(key, f"{option} must be a positive number of rupees")
        if scaled != int(scaled):
            error(key, f"{option} must have at most {digits} decimal places for {eff_currency}")
    if not math.isfinite(a.hours * 3600) or a.hours <= 0:
        error("hours", "--hours must be a positive number")
    if a.hours * 3600 < 1:
        error("hours", "--hours must be at least 1 second (1/3600 hour)")
    try:
        store.validate_mission_bounds(a.budget, a.hours)
    except ValueError as exc:
        error("budget_inr" if str(exc).startswith("budget ") else "hours", f"--{exc}")
    from mcp_server.server import _inr
    budget_paise = int(a.budget * scale)
    amount = _inr(budget_paise, signed_currency)
    if digits == 2:
        amount = amount.removesuffix(".00")
    max_intent_chars = 500
    if a.intent and len(a.intent) > max_intent_chars:
        error("intent", f"--intent must be at most {max_intent_chars} characters")
    intent = (a.intent if a.intent and a.intent.strip() else
              f"Buy {', '.join(categories)} items within {amount}")
    cap = None if a.max_item_price is None else int(a.max_item_price * scale)
    confirm_over = None if a.confirm_over is None else int(a.confirm_over * scale)
    with store.locked():
        rec = store.new_mission(intent=intent, budget_paise=budget_paise,
                                allowed=categories, forbidden=forbidden, hours=a.hours,
                                max_item_price_paise=cap, confirm_over_paise=confirm_over,
                                currency=signed_currency)
    _print({k: rec[k] for k in ("mission_id", "intent", "currency", "budget_paise", "max_item_price_paise",
                                 "confirm_over_paise", "allowed_categories",
                                 "forbidden_categories", "expires_at")
            if k in rec})
    print(f"\nSigned. Your agent can now shop inside mission {rec['mission_id']}.", file=sys.stderr)
    if eff_currency != "INR":
        print(
            f"Warning: no product in the built-in catalog is priced in {eff_currency} (catalog uses INR).",
            file=sys.stderr,
        )
    return 0


def _local(ap: argparse.ArgumentParser, a: argparse.Namespace) -> int:
    """The commands that use the local store."""
    if a.cmd == "mission" and a.action == "list":
        from mcp_server.server import tool_list_missions
        listed = tool_list_missions()
        if a.status:
            listed["missions"] = [view for view in listed["missions"] if view["status"] == a.status]
        _print(listed)
    elif a.cmd == "mission" and a.action in ("revoke", "inspect") and not a.mission_id.strip():
        print("mission id is required", file=sys.stderr)
        return 2
    elif a.cmd == "mission" and a.action == "revoke":
        mid = a.mission_id.strip()
        ms = store.missions()
        if mid not in ms:
            print(f"unknown mission {mid}", file=sys.stderr)
            return 1
        store.audit_entries()
        if ms[mid].get("revoked"):
            print(f"already revoked {mid}")
            return 0
        ms[mid]["revoked"] = True
        store.save_missions(ms)
        store.append_audit({"type": "MISSION_REVOKED", "mission_id": mid, "by": "user-cli"})
        print(f"revoked {mid}")
    elif a.cmd == "mission" and a.action == "inspect":
        mid = a.mission_id.strip()
        res = _inspect(mid)
        if res is None:
            print(f"unknown mission {mid}", file=sys.stderr)
            return 1
        _print(res)
    elif a.cmd == "catalog" and a.action == "categories":
        from mcp_server.server import tool_list_categories
        _print(tool_list_categories())
    elif a.cmd == "catalog" and a.action == "search":
        from mcp_server.server import tool_search_catalog
        if a.max_price is not None and (not math.isfinite(a.max_price) or a.max_price < 0):
            ap.error("--max-price must be a non-negative number of rupees")
        if a.search_text is not None and a.query is not None:
            ap.error("use either the positional query or --query")
        query = a.search_text if a.search_text is not None else a.query
        res = tool_search_catalog(query=query if query is not None else "", category=a.category,
                                  max_price_inr=a.max_price, max_results=a.limit,
                                  cursor=a.cursor)
        _print(res)
        return 1 if ("valid_categories" in res or "error" in res) else 0
    elif a.cmd == "catalog" and a.action == "get":
        from mcp_server.server import tool_get_product
        res = tool_get_product(a.sku) if a.sku.strip() else {"error": "sku is required"}
        _print(res)
        return 1 if "error" in res else 0
    elif a.cmd == "orders":
        if a.action == "get":
            if a.mission is not None:
                ap.error("--mission filters the orders list and cannot be used with get")
            if not a.order_id.strip():
                _print({"error": "order id is required"})
                return 1
            from mcp_server.server import tool_get_order
            res = tool_get_order(a.order_id)
            _print(res)
            return 1 if "error" in res else 0
        elif a.mission is None:
            _print(list(store.orders().values()))
        else:
            from mcp_server.server import tool_list_orders
            if not a.mission.strip():
                ap.error("--mission requires a non-empty mission ID")
            if a.mission not in store.missions():
                print(f"unknown mission {a.mission}", file=sys.stderr)
                return 1
            _print(tool_list_orders(mission_id=a.mission))
    elif a.cmd == "audit" and a.action == "log":
        if a.mission is not None and not a.mission.strip():
            ap.error("--mission requires a non-empty mission ID")
        entries, report = store.inspect_audit()
        # A damaged log must still report its verified prefix and exit 2.
        if report["ok"] and a.mission is not None and a.mission not in store.missions():
            print(f"unknown mission {a.mission}", file=sys.stderr)
            return 1
        _print(_audit_rows(entries, a.limit, a.mission))
        if not report["ok"]:
            detail = report.get("error", f"broken chain at sequence {report['first_bad_seq']}")
            print(f"audit.jsonl: {detail}", file=sys.stderr)
            return 2
    elif a.cmd == "audit":
        res = store.verify_audit()
        _print(res)
        return 0 if res["ok"] else 2
    elif a.cmd == "config":
        config = _client_config(a.client)
        print(_render_client_config(a.client)) if a.client in {"codex", "goose"} else _print(config)
        if a.client == "vscode":
            payload = json.dumps({"name": "sellable", **config["servers"]["sellable"]})
            # Keep apostrophes inside JSON so the entire argument can be single-quoted.
            payload = payload.replace("'", "\\u0027")
            print(f"code --add-mcp '{payload}'", file=sys.stderr)
    return 0


def _render_client_config(client: str) -> str:
    # Codex reads TOML and Goose reads YAML. Build both from the same
    # server entry as the JSON clients so the formats cannot drift.
    server = _client_config(client)["mcpServers"]["sellable"]
    command = json.dumps(server["command"])
    args = json.dumps(server["args"])
    env = server.get("env", {})
    if client == "codex":
        lines = ["[mcp_servers.sellable]", f"command = {command}", f"args = {args}"]
        if env:
            lines.append("")
            lines.append("[mcp_servers.sellable.env]")
            lines.extend(f"{key} = {json.dumps(value)}" for key, value in env.items())
        return "\n".join(lines)
    lines = ["extensions:", "  sellable:", "    name: sellable", f"    cmd: {command}", f"    args: {args}", "    type: stdio", "    enabled: true"]
    if env:
        lines.append("    envs:")
        lines.extend(f"      {key}: {json.dumps(value)}" for key, value in env.items())
    return "\n".join(lines)
