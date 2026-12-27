"""Do two MCP server processes that share one SELLABLE_HOME ever spend one approval twice?

    python -m research.two_process.probe [rounds]

Each round signs a mission, gets one approval and sends the same place_order to two processes at
once. The orders are simulated. It then restores an old copy of the directory and tries again.
"""
import json
import multiprocessing as mp
import os
import shutil
import sys
import tempfile
from collections import Counter

BOOK = [{"sku": "XKIDS-001", "qty": 1}]


def call(home: str, name: str, **args) -> dict:
    from mcp_server import server
    os.environ["SELLABLE_HOME"] = home
    reply = json.loads(server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                              "params": {"name": name, "arguments": args}}))
    return reply["result"].get("structuredContent", {"status": "ERROR"})


def buyer(inbox, outbox, barrier) -> None:
    for home, approval in iter(inbox.get, None):
        barrier.wait()
        outbox.put(call(home, "place_order", approval_id=approval)["status"])


def approve(home: str) -> str:
    from mcp_server import store
    os.environ["SELLABLE_HOME"] = home
    mission = store.new_mission(intent="Books only", budget_paise=50000, allowed=["books"],
                                forbidden=[], hours=1, by="probe")
    return call(home, "propose_purchase", mission_id=mission["mission_id"], items=BOOK)["approval_id"]


def race(rounds: int) -> dict:
    from mcp_server import store
    ctx = mp.get_context("spawn")
    barrier, outbox, inboxes = ctx.Barrier(2), ctx.Queue(), [ctx.Queue(), ctx.Queue()]
    buyers = [ctx.Process(target=buyer, args=(q, outbox, barrier), daemon=True) for q in inboxes]
    for p in buyers:
        p.start()
    seen: Counter = Counter()
    for _ in range(rounds):
        with tempfile.TemporaryDirectory() as home:
            approval = approve(home)
            for q in inboxes:
                q.put((home, approval))
            paid = [outbox.get(timeout=60) for _ in buyers].count("PAID")
            seen["paid twice"] += paid == 2
            seen["paid once"] += paid == 1
            seen["paid order missing from the file"] += len(store.orders()) < paid
            seen["audit log damaged"] += not store.verify_audit()["ok"]
    for q in inboxes:
        q.put(None)
    return {"rounds": rounds, **seen}


def restore() -> dict:
    with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as backup:
        approval = approve(home)
        shutil.copytree(home, backup, dirs_exist_ok=True)
        first, replay = (call(home, "place_order", approval_id=approval)["status"] for _ in range(2))
        shutil.rmtree(home)
        shutil.copytree(backup, home)
        return {"first": first, "replay": replay,
                "after restoring the old copy": call(home, "place_order", approval_id=approval)["status"]}


if __name__ == "__main__":
    print(json.dumps({"race": race(int(sys.argv[1]) if len(sys.argv) > 1 else 100),
                      "restore": restore()}, indent=2))
