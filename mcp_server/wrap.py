"""Stdio MCP proxy (`sellable-mcp wrap`) enforcing a signed tool-allowlist mandate."""
from __future__ import annotations

import json
import secrets
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from mcp_server import store

FORBIDDEN_TOOL_TOKENS = ("withdraw", "transfer")
BLOCKED_CAPABILITY_PREFIXES = ("resources/", "prompts/")


class MandateError(Exception):
    """Raised when a mandate file is missing, malformed, expired, or has an invalid signature."""


def _is_forbidden_tool(name: str) -> bool:
    low = name.strip().lower()
    return any(tok in low for tok in FORBIDDEN_TOOL_TOKENS)


def _canonical_payload(mandate: dict[str, Any]) -> str:
    payload = {k: v for k, v in mandate.items() if k != "signature"}
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def create_mandate(
    allowed_tools: list[str],
    *,
    hours: float = 24.0,
    now: int | None = None,
) -> dict[str, Any]:
    """Create and sign a mandate dict using the local SELLABLE key."""
    if not allowed_tools:
        raise MandateError("At least one --allow tool is required.")
    cleaned: list[str] = []
    for tool in allowed_tools:
        name = tool.strip()
        if not name:
            raise MandateError("Tool name cannot be empty.")
        if _is_forbidden_tool(name):
            raise MandateError(f"Tool '{name}' cannot be allowlisted.")
        if name not in cleaned:
            cleaned.append(name)
    if hours <= 0:
        raise MandateError("Mandate lifetime --hours must be positive.")
    ts = int(time.time()) if now is None else now
    mandate: dict[str, Any] = {
        "mandate_id": f"mnd_{secrets.token_hex(8)}",
        "allowed_tools": cleaned,
        "created_at": ts,
        "expires_at": ts + int(hours * 3600),
    }
    k = store.key(create=True)
    assert k is not None
    mandate["signature"] = store.sign(_canonical_payload(mandate), k)
    return mandate


def verify_mandate(
    mandate: dict[str, Any],
    *,
    k: bytes | None = None,
    now: int | None = None,
) -> list[str]:
    """Verify mandate signature, expiry, and tool allowlist. Returns allowed tool names."""
    if not isinstance(mandate, dict):
        raise MandateError("Mandate must be a JSON object.")
    sig = mandate.get("signature")
    if not isinstance(sig, str) or not sig:
        raise MandateError("Mandate is missing signature.")
    key_bytes = store.key(create=False) if k is None else k
    if not store.verify_fn(key_bytes)(_canonical_payload(mandate), sig):
        raise MandateError("Mandate signature verification failed.")
    expires_at = mandate.get("expires_at")
    if not isinstance(expires_at, int) or isinstance(expires_at, bool):
        raise MandateError("Mandate is missing integer expires_at.")
    ts = int(time.time()) if now is None else now
    if ts >= expires_at:
        raise MandateError("Mandate has expired.")
    tools = mandate.get("allowed_tools")
    if not isinstance(tools, list) or not tools or not all(isinstance(t, str) and t.strip() for t in tools):
        raise MandateError("Mandate allowed_tools must be a non-empty list of tool names.")
    for t in tools:
        if _is_forbidden_tool(t):
            raise MandateError(f"Forbidden tool '{t}' in mandate allowlist.")
    return [t.strip() for t in tools]


def load_mandate(path: Path, *, now: int | None = None) -> tuple[dict[str, Any], list[str]]:
    """Load and verify a signed mandate JSON file."""
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, json.JSONDecodeError) as exc:
        raise MandateError(f"Could not read mandate {path}: {exc}") from exc
    allowed = verify_mandate(data, now=now)
    return data, allowed


def _jsonrpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _audit_wrap(mandate_id: str, tool: str, decision: str) -> None:
    store.append_audit({
        "type": "WRAP_CALL",
        "mandate_id": mandate_id,
        "tool": tool,
        "decision": decision,
    })


def run_wrap(
    mandate_path: Path,
    upstream_cmd: list[str],
    *,
    stdin: Any = None,
    stdout: Any = None,
) -> int:
    """Run an upstream stdio MCP server behind a signed mandate."""
    if not upstream_cmd:
        print("Upstream command is required after --.", file=sys.stderr)
        return 2
    try:
        mandate, allowed_list = load_mandate(mandate_path)
    except MandateError as exc:
        print(f"Mandate error: {exc}", file=sys.stderr)
        return 2

    allowed = set(allowed_list)
    mandate_id = str(mandate.get("mandate_id", ""))
    in_stream = sys.stdin if stdin is None else stdin
    out_stream = sys.stdout if stdout is None else stdout

    proc = subprocess.Popen(
        upstream_cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=sys.stderr,
        text=True,
        bufsize=1,
    )
    assert proc.stdin is not None and proc.stdout is not None
    proc_stdin = proc.stdin
    proc_stdout = proc.stdout

    def send_client(obj: dict[str, Any]) -> None:
        out_stream.write(json.dumps(obj, ensure_ascii=False) + "\n")
        out_stream.flush()

    def forward_upstream(req: dict[str, Any]) -> dict[str, Any] | None:
        proc_stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
        proc_stdin.flush()
        if "id" not in req:
            return None
        line = proc_stdout.readline()
        if not line:
            return _jsonrpc_error(req["id"], -32000, "Upstream MCP server closed stdout.")
        return json.loads(line)

    try:
        for raw_line in in_stream:
            line = raw_line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except json.JSONDecodeError:
                send_client(_jsonrpc_error(None, -32700, "Parse error"))
                continue

            method = req.get("method", "")
            req_id = req.get("id")

            if any(method.startswith(p) for p in BLOCKED_CAPABILITY_PREFIXES):
                if req_id is not None:
                    send_client(_jsonrpc_error(req_id, -32601, f"Method '{method}' is blocked by mandate wrapper."))
                continue

            if method == "tools/list":
                resp = forward_upstream(req)
                if resp is not None and "result" in resp and isinstance(resp["result"], dict):
                    tools = resp["result"].get("tools")
                    if isinstance(tools, list):
                        resp["result"]["tools"] = [
                            t for t in tools
                            if isinstance(t, dict)
                            and isinstance(t.get("name"), str)
                            and t["name"] in allowed
                            and not _is_forbidden_tool(t["name"])
                        ]
                if resp is not None:
                    send_client(resp)
                continue

            if method == "tools/call":
                params = req.get("params") or {}
                tool_name = params.get("name") if isinstance(params, dict) else None
                if not isinstance(tool_name, str) or not tool_name:
                    if req_id is not None:
                        send_client(_jsonrpc_error(req_id, -32602, "Missing tool name."))
                    continue
                try:
                    verify_mandate(mandate)
                except MandateError as exc:
                    _audit_wrap(mandate_id, tool_name, "REFUSED")
                    if req_id is not None:
                        send_client(_jsonrpc_error(req_id, -32003, f"Mandate invalid: {exc}"))
                    continue
                if tool_name not in allowed or _is_forbidden_tool(tool_name):
                    _audit_wrap(mandate_id, tool_name, "REFUSED")
                    if req_id is not None:
                        send_client(_jsonrpc_error(req_id, -32003, f"Tool '{tool_name}' is not allowlisted by mandate."))
                    continue
                resp = forward_upstream(req)
                _audit_wrap(mandate_id, tool_name, "FORWARDED")
                if resp is not None:
                    send_client(resp)
                continue

            resp = forward_upstream(req)
            if resp is not None:
                send_client(resp)
    finally:
        if proc.stdin:
            proc.stdin.close()
        proc.wait(timeout=5)
    return proc.returncode or 0
