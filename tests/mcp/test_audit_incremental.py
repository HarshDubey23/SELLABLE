"""Regression tests for file-backed audit append performance (#105)."""
from __future__ import annotations

import json
import os
import sqlite3

import pytest

from mcp_server import server, store


@pytest.fixture
def log(tmp_path, monkeypatch):
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    return tmp_path / "audit.jsonl"


def seed(log, n):
    prev = store.GENESIS
    with log.open("wb") as f:
        for i in range(n):
            body = {"type": "TEST", "value": "aaaa", "ts": 1, "seq": i}
            digest = store._entry_hash(prev, body)
            f.write(json.dumps({"body": body, "prev": prev, "hash": digest}).encode() + b"\n")
            prev = digest


def count_hashes(monkeypatch):
    calls = []
    original = store._entry_hash

    def counted(prev, body):
        calls.append(prev)
        return original(prev, body)

    monkeypatch.setattr(store, "_entry_hash", counted)
    return calls


def test_warm_append_does_not_rehash_history(log, monkeypatch):
    seed(log, 8000)
    calls = count_hashes(monkeypatch)
    store.append_audit({"type": "FIRST"})
    assert len(calls) == 8001
    calls.clear()
    entry = store.append_audit({"type": "SECOND"})
    assert entry["body"]["seq"] == 8001
    assert len(calls) <= 2
    calls.clear()
    assert store.verify_audit()["entries"] == 8002
    assert len(calls) == 8002  # explicit verification never trusts the append cache


@pytest.mark.parametrize("restore_mtime", [False, True])
def test_same_size_old_line_edit_refuses_append(log, restore_mtime):
    seed(log, 5)
    store.append_audit({"type": "FIRST"})
    before = log.stat()
    damaged = log.read_bytes().replace(b"aaaa", b"bbbb", 1)
    log.write_bytes(damaged)
    if restore_mtime:
        os.utime(log, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert log.stat().st_size == before.st_size
    with pytest.raises(store.AuditError, match="sellable-mcp audit verify"):
        store.append_audit({"type": "SECOND"})
    assert log.read_bytes() == damaged


@pytest.mark.parametrize("damage", [lambda data: data[:-5], lambda data: data + b"junk\n",
                                    lambda data: data.split(b"\n", 1)[1]])
def test_changed_history_refuses_append(log, damage):
    seed(log, 5)
    store.append_audit({"type": "FIRST"})
    damaged = damage(log.read_bytes())
    log.write_bytes(damaged)
    with pytest.raises(store.AuditError):
        store.append_audit({"type": "SECOND"})
    assert log.read_bytes() == damaged


def test_replaced_file_is_reverified(log, monkeypatch):
    seed(log, 5)
    store.append_audit({"type": "FIRST"})
    replacement = log.with_name("replacement")
    replacement.write_bytes(log.read_bytes())
    replacement.replace(log)
    calls = count_hashes(monkeypatch)
    store.append_audit({"type": "SECOND"})
    assert len(calls) == 7


def test_valid_unterminated_entry_can_be_extended(log):
    seed(log, 2)
    log.write_bytes(log.read_bytes().rstrip(b"\n"))
    store.append_audit({"type": "NEXT"})
    assert store.verify_audit()["entries"] == 3
    assert store.verify_audit()["ok"]


def test_place_order_and_verify_tool_check_whole_log(log, monkeypatch):
    seed(log, 5)
    store.append_audit({"type": "FIRST"})
    calls = count_hashes(monkeypatch)
    assert server.tool_place_order("unknown")["status"] == "REFUSED"
    assert len(calls) == 6
    calls.clear()
    assert server.TOOL_FUNCS["verify_audit_log"]()["ok"]
    assert len(calls) == 6


def test_sqlite_still_verifies_every_append(tmp_path, monkeypatch):
    db = sqlite3.connect(tmp_path / "audit.db")
    db.execute("CREATE TABLE audit(seq INTEGER PRIMARY KEY,body TEXT)")
    token = store.database.set(db)
    try:
        store.append_audit({"type": "FIRST"})
        calls = count_hashes(monkeypatch)
        store.append_audit({"type": "SECOND"})
        assert len(calls) == 2
        assert store.verify_audit()["entries"] == 2
    finally:
        store.database.reset(token)
        db.close()


def test_fallback_compares_bytes_even_with_unchanged_metadata(log, monkeypatch):
    seed(log, 5)
    store.append_audit({"type": "FIRST"})
    before = log.stat()
    # Simulate the final write time becoming visible only after handle close.
    os.utime(log, ns=(before.st_atime_ns, before.st_mtime_ns + 1_000_000_000))
    calls = count_hashes(monkeypatch)
    store.append_audit({"type": "SECOND"})
    assert len(calls) == 1
    # Simulate a filesystem whose timestamps cannot uniquely identify edits.
    identity = store._identity(log.stat())
    monkeypatch.setattr(store, "_identity", lambda st: identity)
    damaged = log.read_bytes().replace(b"aaaa", b"bbbb", 1)
    log.write_bytes(damaged)
    with pytest.raises(store.AuditError):
        store.append_audit({"type": "THIRD"})
    assert log.read_bytes() == damaged


def test_locked_concurrent_appends_keep_one_chain(log):
    from concurrent.futures import ThreadPoolExecutor

    def append_many(_):
        for _ in range(10):
            with store.locked():
                store.append_audit({"type": "CONCURRENT"})

    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(append_many, range(4)))
    report = store.verify_audit()
    assert report["ok"] and report["entries"] == 40
    assert [entry["body"]["seq"] for entry in store.audit_entries()] == list(range(40))


def test_two_plain_appends_with_windows_ctime_mismatch(log, monkeypatch):
    """Path stat and descriptor stat need not agree on Windows ctime."""
    from types import SimpleNamespace

    original_stat = type(log).stat

    def path_stat(path, *args, **kwargs):
        stat = original_stat(path, *args, **kwargs)
        if path == log:
            return SimpleNamespace(st_dev=stat.st_dev, st_ino=stat.st_ino,
                                   st_size=stat.st_size, st_mtime_ns=stat.st_mtime_ns,
                                   st_ctime_ns=stat.st_ctime_ns + 100)
        return stat

    monkeypatch.setattr(type(log), "stat", path_stat)
    first = store.append_audit({"type": "FIRST"})
    second = store.append_audit({"type": "SECOND"})
    assert second["prev"] == first["hash"]
    assert second["body"]["seq"] == 1
    assert store.verify_audit()["entries"] == 2


def test_coarse_posix_timestamps_cannot_hide_same_size_tampering(log, monkeypatch):
    seed(log, 5)
    original_identity = store._identity

    def coarse_identity(stat):
        dev, inode, size, _, _ = original_identity(stat)
        # Both writes occur within a single observable filesystem tick.
        return dev, inode, size, 1_000_000_000, 1_000_000_000

    monkeypatch.setattr(store, "_identity", coarse_identity)
    store.append_audit({"type": "FIRST"})
    before = coarse_identity(log.stat())
    damaged = log.read_bytes().replace(b"aaaa", b"bbbb", 1)
    log.write_bytes(damaged)
    assert coarse_identity(log.stat()) == before
    with pytest.raises(store.AuditError, match="sellable-mcp audit verify"):
        store.append_audit({"type": "SECOND"})
    assert log.read_bytes() == damaged


def test_context_local_stores_keep_separate_heads_and_refuse_damage(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    homes = [tmp_path / "first", tmp_path / "second"]

    def append_many(path):
        with store.use_home(path):
            seed(store.home() / "audit.jsonl", 5)
            for _ in range(10):
                with store.locked():
                    store.append_audit({"type": path.name})
            return store.verify_audit()

    with ThreadPoolExecutor(max_workers=2) as executor:
        reports = list(executor.map(append_many, homes))
    assert all(report["ok"] and report["entries"] == 15 for report in reports)
    assert reports[0]["head"] != reports[1]["head"]

    with store.use_home(homes[0]):
        path = store.home() / "audit.jsonl"
        damaged = path.read_bytes().replace(b"aaaa", b"bbbb", 1)
        path.write_bytes(damaged)
        with pytest.raises(store.AuditError):
            store.append_audit({"type": "REFUSE"})
        assert path.read_bytes() == damaged

    with store.use_home(homes[1]):
        entry = store.append_audit({"type": "CONTINUE"})
        assert entry["prev"] == reports[1]["head"]
        assert entry["body"]["seq"] == 15
        assert store.verify_audit() == {"ok": True, "entries": 16, "head": entry["hash"]}
