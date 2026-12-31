from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

from mcp_server import cli, store
from mcp_server.wrap import MandateError, create_mandate, run_wrap, verify_mandate


@pytest.fixture()
def sellable_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "sellable_home"
    home.mkdir()
    monkeypatch.setenv("SELLABLE_HOME", str(home))
    return home


def test_mandate_rejects_forbidden_tools(sellable_home: Path) -> None:
    for bad in ("withdraw", "transfer", "wire_transfer", "WITHDRAW_ALL"):
        with pytest.raises(MandateError, match="cannot be allowlisted"):
            create_mandate([bad])


def test_mandate_fails_closed_on_tamper_and_expiry(sellable_home: Path) -> None:
    mandate = create_mandate(["get_quote"], hours=1.0, now=1000)
    assert verify_mandate(mandate, now=1000) == ["get_quote"]

    # Expired
    with pytest.raises(MandateError, match="expired"):
        verify_mandate(mandate, now=1000 + 3600)

    # Tampered allowlist
    tampered = {**mandate, "allowed_tools": ["get_quote", "delete_account"]}
    with pytest.raises(MandateError, match="signature"):
        verify_mandate(tampered, now=1000)


def test_wrap_end_to_end_filters_refuses_forwards_and_audits(sellable_home: Path, tmp_path: Path) -> None:
    mandate_path = tmp_path / "mandate.json"
    assert cli.main(["mandate", "new", "--allow", "get_quote", "--out", str(mandate_path)]) == 0
    assert mandate_path.is_file()

    upstream_log = tmp_path / "upstream.jsonl"
    fake_server = Path(__file__).parent / "fake_upstream_mcp.py"

    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "delete_account", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "get_quote", "arguments": {"sku": "A1"}}},
    ]
    stdin_buf = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n")
    stdout_buf = io.StringIO()

    rc = run_wrap(
        mandate_path,
        [sys.executable, str(fake_server), str(upstream_log)],
        stdin=stdin_buf,
        stdout=stdout_buf,
    )
    assert rc == 0

    responses = [json.loads(line) for line in stdout_buf.getvalue().splitlines() if line.strip()]
    by_id = {r["id"]: r for r in responses}

    # Hidden tools absent from tools/list
    listed_names = [t["name"] for t in by_id[2]["result"]["tools"]]
    assert listed_names == ["get_quote"]

    # Unknown tool refused fail-closed
    assert "error" in by_id[3]
    assert "not allowlisted" in by_id[3]["error"]["message"]

    # Allowed tool forwarded unchanged
    assert by_id[4]["result"] == {"echo_tool": "get_quote", "echo_args": {"sku": "A1"}}

    # Upstream never received the refused call (id=3)
    upstream_reqs = [json.loads(line) for line in upstream_log.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert [r["id"] for r in upstream_reqs] == [1, 2, 4]

    # Both forwarded and refused calls left audit entries and chain verifies
    entries = store.audit_entries()
    wrap_entries = [e["body"] for e in entries if e["body"].get("type") == "WRAP_CALL"]
    assert [(e["tool"], e["decision"]) for e in wrap_entries] == [
        ("delete_account", "REFUSED"),
        ("get_quote", "FORWARDED"),
    ]
    assert store.verify_audit()["ok"] is True


def test_wrap_refuses_to_start_on_invalid_mandate(sellable_home: Path, tmp_path: Path) -> None:
    bad_mandate = tmp_path / "bad.json"
    bad_mandate.write_text('{"allowed_tools": ["get_quote"], "expires_at": 9999999999, "signature": "deadbeef"}')
    upstream_log = tmp_path / "upstream.jsonl"
    fake_server = Path(__file__).parent / "fake_upstream_mcp.py"

    rc = run_wrap(
        bad_mandate,
        [sys.executable, str(fake_server), str(upstream_log)],
        stdin=io.StringIO(""),
        stdout=io.StringIO(),
    )
    assert rc == 2
    assert not upstream_log.exists()
