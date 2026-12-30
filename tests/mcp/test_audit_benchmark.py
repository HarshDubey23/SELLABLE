"""The audit benchmark must use its own store, not the caller's environment."""
from __future__ import annotations

import os

import pytest

from mcp_server import store
from scripts import benchmark_audit_append as benchmark


@pytest.mark.parametrize("count", [0, 5])
def test_measure_isolates_store_and_preserves_home_context(tmp_path, monkeypatch, count):
    env_home = tmp_path / "env"
    env_home.mkdir()
    caller_home = tmp_path / "caller"
    monkeypatch.setenv("SELLABLE_HOME", str(env_home))

    with store.use_home(caller_home):
        original = store.append_audit({"type": "CALLER"})
        caller_log = (caller_home / "audit.jsonl").read_bytes()
        append = store.append_audit

        def checked_append(body):
            # Assert this during the sample, not just after any cleanup.
            assert os.environ["SELLABLE_HOME"] == str(env_home)
            assert store.home() not in (caller_home, env_home)
            return append(body)

        monkeypatch.setattr(store, "append_audit", checked_append)
        assert benchmark.measure(benchmark.seed(count), count) >= 0
        assert store.home() == caller_home
        assert os.environ["SELLABLE_HOME"] == str(env_home)
        assert (caller_home / "audit.jsonl").read_bytes() == caller_log
        assert store.verify_audit() == {"ok": True, "entries": 1, "head": original["hash"]}

    assert store.home() == env_home
    assert not list(env_home.iterdir())


def test_measure_restores_home_on_verification_failure(tmp_path, monkeypatch):
    env_home = tmp_path / "env"
    caller_home = tmp_path / "caller"
    monkeypatch.setenv("SELLABLE_HOME", str(env_home))

    with store.use_home(caller_home):
        with pytest.raises(RuntimeError, match="invalid benchmark seed"):
            benchmark.measure(b"not a valid log\n", 1)
        assert store.home() == caller_home
        assert os.environ["SELLABLE_HOME"] == str(env_home)
        assert not list(caller_home.iterdir())
    assert store.home() == env_home
