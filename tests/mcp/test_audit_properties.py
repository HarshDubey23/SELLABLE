"""Property tests for audit round trips and damage positions (issue #124)."""
import json
import sqlite3
from contextlib import closing, contextmanager
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from mcp_server import store

pytest.importorskip("hypothesis")  # tests/mcp also runs with only pytest installed

from hypothesis import example, given, settings
from hypothesis import strategies as st

SCALARS = st.none() | st.booleans() | st.integers() | st.floats(
    allow_nan=False, allow_infinity=False
) | st.text(max_size=30)
JSON_VALUES = st.recursive(
    SCALARS,
    lambda children: st.lists(children, max_size=4)
    | st.dictionaries(st.text(max_size=20), children, max_size=4),
    max_leaves=12,
)
BODIES = st.dictionaries(st.text(max_size=20), JSON_VALUES, max_size=5)


@contextmanager
def audit_log(backend):
    # Fresh storage per generated example, not per pytest parameter.
    with TemporaryDirectory() as directory, pytest.MonkeyPatch.context() as patch:
        path = Path(directory) / "audit.jsonl"
        patch.setenv("SELLABLE_HOME", directory)
        if backend == "file":
            token = store.database.set(None)
            try:
                yield path, None
            finally:
                store.database.reset(token)
        else:
            with closing(sqlite3.connect(Path(directory) / "merchant.sqlite3")) as db:
                db.execute("CREATE TABLE audit(seq INTEGER PRIMARY KEY, body TEXT)")
                token = store.database.set(db)
                try:
                    yield path, db
                finally:
                    store.database.reset(token)


def append_and_check(bodies):
    entries = []
    for body in bodies:
        entry = store.append_audit(body)
        assert entry["body"] == {**body, "seq": len(entries), "ts": entry["body"]["ts"]}
        assert entry["prev"] == (entries[-1]["hash"] if entries else store.GENESIS)
        entries.append(entry)
        assert store.audit_entries() == entries
        assert store.verify_audit() == {
            "ok": True, "entries": len(entries), "head": entry["hash"]
        }
    return entries


@pytest.mark.parametrize("backend", ["file", "sqlite"])
# Disk I/O can exceed the default per-example deadline on Windows.
@settings(deadline=None)
@given(bodies=st.lists(BODIES, max_size=8))
@example(bodies=[])
@example(bodies=[{"नाम": {"食べ物": ["🍎", None, True, 3.5]}}])
def test_audit_round_trip(backend, bodies):
    with audit_log(backend):
        assert store.verify_audit() == {"ok": True, "entries": 0, "head": store.GENESIS}
        entries = append_and_check(bodies)
        assert store.audit_entries() == entries


def damage(path, db, entries, kind, index):
    if kind == "changed":
        changed = deepcopy(entries[index])
        # The sequence is assigned by append_audit, so this always changes the body.
        changed["body"]["seq"] = -1
        replacement = json.dumps(changed, ensure_ascii=False)
    if db is None:
        lines = path.read_text(encoding="utf-8").split("\n")[:-1]
        if kind == "changed":
            lines[index] = replacement
        elif kind == "deleted":
            del lines[index]
        else:
            lines[index], lines[index + 1] = lines[index + 1], lines[index]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    else:
        rows = db.execute("SELECT seq, body FROM audit ORDER BY seq").fetchall()
        seq, payload = rows[index]
        if kind == "changed":
            db.execute("UPDATE audit SET body = ? WHERE seq = ?", (replacement, seq))
        elif kind == "deleted":
            db.execute("DELETE FROM audit WHERE seq = ?", (seq,))
        else:
            next_seq, next_payload = rows[index + 1]
            db.execute("UPDATE audit SET body = ? WHERE seq = ?", (next_payload, seq))
            db.execute("UPDATE audit SET body = ? WHERE seq = ?", (payload, next_seq))


@pytest.mark.parametrize("backend", ["file", "sqlite"])
@pytest.mark.parametrize("kind", ["changed", "deleted", "reordered"])
@settings(deadline=None)
@given(bodies=st.lists(BODIES, min_size=2, max_size=8), data=st.data())
def test_audit_reports_first_damaged_entry(backend, kind, bodies, data):
    with audit_log(backend) as (path, db):
        entries = append_and_check(bodies)
        # Tail deletion leaves a valid prefix without an external head anchor.
        # Deletion and reordering therefore need a successor to reveal the gap.
        last = len(entries) - (1 if kind == "changed" else 2)
        index = data.draw(st.integers(min_value=0, max_value=last))
        damage(path, db, entries, kind, index)

        prefix, report = store.inspect_audit()
        assert prefix == entries[:index]
        assert report == {
            "ok": False,
            "entries": len(entries) - (kind == "deleted"),
            "first_bad_seq": index,
        }
        assert store.verify_audit() == report
        with pytest.raises(store.AuditError):
            store.append_audit({"type": "should not be appended"})
        assert store.verify_audit() == report
