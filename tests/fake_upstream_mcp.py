"""Minimal fake stdio MCP server for testing `sellable-mcp wrap`."""
from __future__ import annotations

import json
import sys
from pathlib import Path


def main() -> int:
    log_path = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        req = json.loads(line)
        if log_path is not None:
            with log_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(req) + "\n")
        req_id = req.get("id")
        method = req.get("method", "")
        if req_id is None:
            continue
        if method == "initialize":
            resp = {"jsonrpc": "2.0", "id": req_id, "result": {"protocolVersion": "2024-11-05", "capabilities": {}}}
        elif method == "tools/list":
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "tools": [
                        {"name": "get_quote", "description": "Read a price quote"},
                        {"name": "withdraw", "description": "Withdraw funds"},
                        {"name": "delete_account", "description": "Hidden dangerous tool"},
                    ]
                },
            }
        elif method == "tools/call":
            params = req.get("params") or {}
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"echo_tool": params.get("name"), "echo_args": params.get("arguments")},
            }
        else:
            resp = {"jsonrpc": "2.0", "id": req_id, "result": {}}
        sys.stdout.write(json.dumps(resp) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
