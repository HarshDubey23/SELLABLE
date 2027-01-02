"""Local state for the SELLABLE MCP server.

Everything lives in one directory (SELLABLE_HOME, default ~/.sellable):

    key            32 random bytes; signs missions. Created by the CLI, never exposed as a tool.
    missions.json  missions the *user* signed with `sellable-mcp mission new`
    approvals.json single-use approvals minted by the gateway (10-minute expiry)
    orders.json    executed orders
    audit.jsonl    hash-chained log of every proposal, verdict and order
    lock.db        empty; held while a process reads and updates the files above

The agent talks to the server only through MCP tools, and no tool can create a mission,
change a budget, read the key, or move money without a fresh gateway APPROVE.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from apps.api.gateway.types import Mission, canonical_json, signed_fields

GENESIS = "0" * 64
home_override: ContextVar[Path | None] = ContextVar("home_override", default=None)
database: ContextVar[sqlite3.Connection | None] = ContextVar("merchant_db", default=None)


def validate_mission_bounds(budget: int | Decimal, hours: int | float) -> None:
    """Keep both user-side mission creation paths within the same bounds.

    Budget is in rupees; callers retain their own whole-paise/second checks.
    """
    if not 0 < budget <= 10**9:
        raise ValueError(f"budget must be between 1 and {10**9} INR (got {budget})")
    if not 0 < hours <= 720:
        raise ValueError(f"hours must be between 1 and 720 (got {hours})")


class StoreError(ValueError):
    """A store file or folder exists but cannot be used."""


@contextmanager
def use_home(path: str | Path) -> Iterator[None]:
    """Select a store in this context, restoring the caller's selection on exit."""
    token = home_override.set(Path(path))
    try:
        yield
    finally:
        home_override.reset(token)


def home() -> Path:
    p = home_override.get() or Path(os.environ.get("SELLABLE_HOME") or Path.home() / ".sellable")
    p = p.expanduser()
    try:
        p.mkdir(parents=True, exist_ok=True)
    except (FileExistsError, NotADirectoryError) as exc:
        blocker = next((q for q in (p, *p.parents) if q.exists() and not q.is_dir()), p)
        raise StoreError(f"cannot use {p} as SELLABLE_HOME: {blocker} is not a folder") from exc
    return p


_JSON_KINDS = {dict: "object", list: "list", str: "string", bool: "boolean",
               int: "number", float: "number", type(None): "null"}


def _read(name: str, default: Any) -> Any:
    db = database.get()
    if db is not None:
        return {k: json.loads(v) for k, v in db.execute(
            "SELECT id,body FROM records WHERE kind=?", (name,))} or default
    f = home() / name
    if not f.exists():
        return default
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise StoreError(f"{f}: {exc}") from exc
    if not isinstance(data, dict):
        kind = _JSON_KINDS.get(type(data), type(data).__name__)
        raise StoreError(f"{f}: expected a JSON object, got {kind}")
    return data


def _write(name: str, data: Any) -> None:
    db = database.get()
    if db is not None:
        db.execute("DELETE FROM records WHERE kind=?", (name,))
        db.executemany("INSERT INTO records(kind,id,body) VALUES(?,?,?)",
                       ((name, k, json.dumps(v)) for k, v in data.items()))
        return
    f = home() / name
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(f)


@contextmanager
def locked() -> Iterator[None]:
    """Hold the store for one whole tool call or command. Every MCP client starts its own server
    process on the same directory, so an unlocked check-then-write could spend an approval twice."""
    if database.get() is not None:  # merchant mode already runs each call in a transaction
        yield
        return
    lock = sqlite3.connect(home() / "lock.db", timeout=30, isolation_level=None)
    try:
        lock.execute("BEGIN IMMEDIATE")  # the OS releases it if this process dies
        yield
    finally:
        lock.close()


# ---- signing key (user custody) -------------------------------------------------------------

def key(create: bool = False) -> bytes | None:
    f = home() / "key"
    if f.exists():
        try:
            return f.read_bytes()
        except OSError as exc:
            raise StoreError(f"{f}: {exc}") from exc
    if not create:
        return None
    k = secrets.token_bytes(32)
    f.write_bytes(k)
    try:
        f.chmod(0o600)
    except OSError:
        pass
    return k


def sign(blob: str, k: bytes) -> str:
    return hmac.new(k, blob.encode("utf-8"), hashlib.sha256).hexdigest()


def verify_fn(k: bytes | None) -> Callable[..., Any]:
    def verify(blob: str, sig: str) -> bool:
        if not k or not sig:
            return False
        return hmac.compare_digest(sign(blob, k), sig)
    return verify


# ---- missions -----------------------------------------------------------------------------

def missions() -> dict[str, dict[str, Any]]:
    saved: dict[str, dict[str, Any]] = _read("missions.json", {})
    return saved


def save_missions(m: dict[str, dict[str, Any]]) -> None:
    _write("missions.json", m)


def new_mission(*, intent: str, budget_paise: int, allowed: list[str], forbidden: list[str],
                hours: float, by: str = "user-cli",
                max_item_price_paise: int | None = None,
                confirm_over_paise: int | None = None,
                currency: str | None = None) -> dict[str, Any]:
    audit_entries()  # Check before creating a key or saving a mission.
    k = key(create=True)
    assert k is not None
    mid = "m_" + secrets.token_hex(6)
    unsigned = Mission(mission_id=mid, intent=intent, budget_paise=int(budget_paise),
                       allowed_categories=tuple(sorted(allowed)),
                       forbidden_categories=tuple(sorted(forbidden)),
                       upsell_cap=1.0, expires_at=int(time.time() + hours * 3600),
                       max_item_price_paise=max_item_price_paise,
                       confirm_over_paise=confirm_over_paise,
                       currency=currency)
    blob = signed_fields(unsigned)
    record = {**{k_: (list(v) if isinstance(v, tuple) else v) for k_, v in blob.items()},
              "signature": sign(canonical_json(blob), k), "revoked": False,
              "created_at": int(time.time())}
    m = missions()
    m[mid] = record
    save_missions(m)
    optional: dict[str, Any] = {
        k_: blob[k_]
        for k_ in ("max_item_price_paise", "confirm_over_paise", "currency")
        if k_ in blob
    }
    append_audit({"type": "MISSION_SIGNED", "mission_id": mid, "budget_paise": int(budget_paise),
                  "allowed": sorted(allowed), "by": by, **optional})
    return record


def mission_obj(rec: dict[str, Any]) -> Mission:
    return Mission(mission_id=rec["mission_id"], intent=rec["intent"],
                   budget_paise=int(rec["budget_paise"]),
                   allowed_categories=tuple(rec["allowed_categories"]),
                   forbidden_categories=tuple(rec["forbidden_categories"]),
                   upsell_cap=float(rec["upsell_cap"]), expires_at=int(rec["expires_at"]),
                   signature=rec["signature"],
                   # Not converted: an edited value must fail R9, not raise here.
                   max_item_price_paise=rec.get("max_item_price_paise"),
                   confirm_over_paise=rec.get("confirm_over_paise"),
                   currency=rec.get("currency"))


def spent_paise(mission_id: str) -> int:
    return sum(o["amount_paise"] for o in orders().values() if o["mission_id"] == mission_id)


# ---- approvals and orders -----------------------------------------------------------------

def approvals() -> dict[str, dict[str, Any]]:
    saved: dict[str, dict[str, Any]] = _read("approvals.json", {})
    return saved


def save_approvals(a: dict[str, dict[str, Any]]) -> None:
    _write("approvals.json", a)


def orders() -> dict[str, dict[str, Any]]:
    saved: dict[str, dict[str, Any]] = _read("orders.json", {})
    return saved


def save_orders(o: dict[str, dict[str, Any]]) -> None:
    _write("orders.json", o)


def gateway_state() -> dict[str, Any]:
    saved: dict[str, Any] = _read("gateway_state.json", {"proposal_ts": {}, "aborted_missions": []})
    return saved


def save_gateway_state(s: dict[str, Any]) -> None:
    _write("gateway_state.json", s)


# ---- hash-chained audit log -----------------------------------------------------------------

def _entry_hash(prev: str, body: dict[str, Any]) -> str:
    return hashlib.sha256((prev + canonical_json(body)).encode("utf-8")).hexdigest()


class AuditError(ValueError):
    """A damaged audit log cannot accept new events."""


@dataclass(frozen=True)
class _AuditHead:
    identity: tuple[int, int, int, int, int]
    count: int
    head: str
    open_line: bool
    digest: bytes


# Process-local, bounded cache. Explicit verification never uses it.
_verified: dict[Path, _AuditHead] = {}


def _identity(st: os.stat_result) -> tuple[int, int, int, int, int]:
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def _remember(path: Path, head: _AuditHead) -> None:
    if len(_verified) >= 128:
        _verified.clear()
    _verified[path] = head


def _verify_lines(lines: list[bytes]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Return the verified prefix and the first failure, without skipping damage."""
    entries: list[dict[str, Any]] = []
    prev = GENESIS
    count = sum(bool(line.strip()) for line in lines)
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        bad = {"ok": False, "entries": count, "first_bad_seq": len(entries)}
        try:
            entry = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return entries, {**bad, "error": f"line {number} is not valid JSON"}
        if not isinstance(entry, dict) or not isinstance(entry.get("body"), dict):
            return entries, {**bad, "error": f"line {number} is not an audit entry"}
        if entry.get("prev") != prev or entry.get("hash") != _entry_hash(prev, entry["body"]):
            return entries, bad
        entries.append(entry)
        prev = entry["hash"]
    return entries, {"ok": True, "entries": count, "head": prev}


def inspect_audit() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Always verify the whole chain; a successful file scan can warm append's cache."""
    db = database.get()
    if db is not None:
        return _verify_lines([row[0].encode() for row in db.execute("SELECT body FROM audit ORDER BY seq")])
    path = (home() / "audit.jsonl").absolute()
    _verified.pop(path, None)
    try:
        with path.open("rb") as f:
            before = _identity(os.fstat(f.fileno()))
            data = f.read()
            after = _identity(os.fstat(f.fileno()))
    except FileNotFoundError:
        return _verify_lines([])
    except OSError as exc:
        raise StoreError(f"{path}: {exc}") from exc
    entries, report = _verify_lines(data.splitlines())
    if report["ok"] and before == after and len(data) == after[2]:
        _remember(path, _AuditHead(after, len(entries), report["head"],
                                  bool(data) and not data.endswith(b"\n"),
                                  hashlib.sha256(data).digest()))
    return entries, report


def _audit_error(report: dict[str, Any]) -> AuditError:
    detail = report.get("error", f"broken chain at sequence {report['first_bad_seq']}")
    return AuditError(f"audit.jsonl: {detail}. Run sellable-mcp audit verify")


def audit_entries() -> list[dict[str, Any]]:
    entries, report = inspect_audit()
    if not report["ok"]:
        raise _audit_error(report)
    return entries


def _new_entry(body: dict[str, Any], count: int, prev: str) -> dict[str, Any]:
    body = {**body, "ts": int(time.time()), "seq": count}
    return {"body": body, "prev": prev, "hash": _entry_hash(prev, body)}


def append_audit(body: dict[str, Any]) -> dict[str, Any]:
    db = database.get()
    if db is not None:
        entries = audit_entries()
        entry = _new_entry(body, len(entries), entries[-1]["hash"] if entries else GENESIS)
        db.execute("INSERT INTO audit(body) VALUES(?)", (json.dumps(entry),))
        return entry

    path = (home() / "audit.jsonl").absolute()
    cached = _verified.pop(path, None)
    try:
        # The caller's store.locked() serialises cooperating writers. Inspect and
        # append through the same descriptor, not two separate path opens.
        with path.open("a+b") as f:
            before = _identity(os.fstat(f.fileno()))
            # Metadata alone cannot establish that the historical bytes are
            # unchanged (coarse POSIX timestamps, restored mtime, Windows ctime).
            # Check the digest on every platform. A matching digest avoids
            # parsing and hashing every individual entry again.
            f.seek(0)
            data = f.read()
            if _identity(os.fstat(f.fileno())) != before or len(data) != before[2]:
                raise AuditError("audit.jsonl: changed during verification. Run sellable-mcp audit verify")
            fingerprint = hashlib.sha256(data)
            if (cached is None or cached.identity[:3] != before[:3]
                    or cached.digest != fingerprint.digest()):
                entries, report = _verify_lines(data.splitlines())
                if not report["ok"]:
                    raise _audit_error(report)
                cached = _AuditHead(before, len(entries), report["head"],
                                    bool(data) and not data.endswith(b"\n"), fingerprint.digest())

            entry = _new_entry(body, cached.count, cached.head)
            payload = (("\n" if cached.open_line else "")
                       + json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8")
            # Compare timestamps only between stats of the same descriptor.
            # Windows path.stat() may report a different ctime; the path check
            # only detects replacement or a size change, not timestamp drift.
            if (_identity(os.fstat(f.fileno())) != before
                    or _identity(path.stat())[:3] != before[:3]):
                raise AuditError("audit.jsonl: changed before append. Run sellable-mcp audit verify")
            f.write(payload)
            f.flush()
            after = _identity(os.fstat(f.fileno()))
            if after[:2] == before[:2] and after[2] == before[2] + len(payload):
                fingerprint.update(payload)
                _remember(path, _AuditHead(after, cached.count + 1, entry["hash"], False,
                                          fingerprint.digest()))
            return entry
    except OSError as exc:
        raise StoreError(f"{path}: {exc}") from exc


def verify_audit() -> dict[str, Any]:
    return inspect_audit()[1]
