"""Offline latency benchmark for the stdio MCP money path."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from apps.api.products import CATALOG
from mcp_server import store

SKU = "BALL-002"
HISTORY_SKU = "BAT-001"


def seed_history(count):
    """Build synthetic history in linear time, outside the timed calls."""
    product = CATALOG[HISTORY_SKU]
    amount = product["price_paise"]
    mission = store.new_mission(
        intent="Synthetic historical orders", budget_paise=amount * count,
        allowed=[product["category"]], forbidden=[], hours=1, by="benchmark",
    )
    mid = mission["mission_id"]
    now = int(time.time())
    orders, approvals = {}, {}
    entries = store.audit_entries()
    prev = entries[-1]["hash"]
    seq = len(entries)
    with (store.home() / "audit.jsonl").open("a", encoding="utf-8") as log:
        for i in range(count):
            oid, aid = f"bench_order_{i}", f"bench_approval_{i}"
            proposal_hash = hashlib.sha256(oid.encode()).hexdigest()
            orders[oid] = {
                "order_id": oid, "mission_id": mid, "status": "PAID",
                "provider": "simulated", "payee": "SELLABLE-DEMO",
                "items": [{"sku": HISTORY_SKU, "qty": 1,
                           "name": product["name"], "unit_paise": amount}],
                "amount_paise": amount, "amount": f"INR {amount / 100:.2f}",
                "proposal_hash": proposal_hash, "created_at": now,
            }
            approvals[aid] = {
                "mission_id": mid, "items": [[HISTORY_SKU, 1]],
                "amount_paise": amount, "proposal_hash": proposal_hash,
                "used": True, "expires_at": now,
            }
            for event in (
                {"type": "PROPOSAL", "mission_id": mid,
                 "items": [[HISTORY_SKU, 1]], "total_paise": amount,
                 "decision": "APPROVE", "proposal_hash": proposal_hash},
                {"type": "ORDER", "mission_id": mid, "order_id": oid,
                 "amount_paise": amount, "proposal_hash": proposal_hash},
            ):
                body = {**event, "ts": now, "seq": seq}
                digest = store._entry_hash(prev, body)
                log.write(json.dumps({"body": body, "prev": prev, "hash": digest}) + "\n")
                prev, seq = digest, seq + 1
    store.save_orders(orders)
    store.save_approvals(approvals)


def stats(values):
    ordered = sorted(values)
    return {
        "samples": len(values),
        "p50_ms": round(statistics.median(values), 3),
        "p95_ms": round(ordered[math.ceil(0.95 * len(ordered)) - 1], 3),
    }


def benchmark(prior_orders, samples):
    previous = os.environ.get("SELLABLE_HOME")
    with tempfile.TemporaryDirectory(prefix="sellable-bench-") as folder:
        try:
            os.environ["SELLABLE_HOME"] = folder
            seed_history(prior_orders)
            product = CATALOG[SKU]
            # A fresh signed mission for each pair avoids the R6 rate limit.
            missions = [
                store.new_mission(
                    intent="Offline benchmark", budget_paise=product["price_paise"],
                    allowed=[product["category"]], forbidden=[], hours=1, by="benchmark",
                )["mission_id"]
                for _ in range(samples)
            ]
            initial = store.verify_audit()
            if not initial["ok"] or len(store.orders()) != prior_orders:
                raise RuntimeError("Invalid synthetic history")
            env = {**os.environ, "SELLABLE_LOG_FORMAT": "", "SELLABLE_OTEL": "0"}
            timings = {name: [] for name in (
                "propose_purchase", "place_order", "verify_audit_log"
            )}
            with subprocess.Popen(
                [sys.executable, "-m", "mcp_server.server"],
                cwd=ROOT, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                text=True, encoding="utf-8",
            ) as proc:
                try:
                    request_id = 0

                    def request(method, params):
                        nonlocal request_id
                        request_id += 1
                        payload = {"jsonrpc": "2.0", "id": request_id,
                                   "method": method, "params": params}
                        proc.stdin.write(json.dumps(payload) + "\n")
                        proc.stdin.flush()
                        line = proc.stdout.readline()
                        if not line:
                            raise RuntimeError("MCP server stopped unexpectedly")
                        result = json.loads(line)
                        if result.get("id") != request_id or "error" in result:
                            raise RuntimeError(f"MCP request failed: {result}")
                        return result["result"]

                    def call(name, **arguments):
                        start = time.perf_counter()
                        result = request("tools/call", {"name": name, "arguments": arguments})
                        elapsed = (time.perf_counter() - start) * 1000
                        if result.get("isError"):
                            raise RuntimeError(f"{name}: {result}")
                        return result["structuredContent"], elapsed

                    request("initialize", {"protocolVersion": "2025-06-18",
                                           "capabilities": {}, "clientInfo": {
                                               "name": "sellable-benchmark", "version": "1"}})
                    for mid in missions:
                        proposed, elapsed = call(
                            "propose_purchase", mission_id=mid, items=[{"sku": SKU, "qty": 1}]
                        )
                        if proposed.get("decision") != "APPROVE":
                            raise RuntimeError(f"Proposal refused: {proposed}")
                        timings["propose_purchase"].append(elapsed)
                        aid = proposed["approval_id"]
                        order, elapsed = call("place_order", approval_id=aid)
                        if order.get("status") != "PAID" or order.get("provider") != "simulated":
                            raise RuntimeError(f"Order failed: {order}")
                        timings["place_order"].append(elapsed)
                        audit, elapsed = call("verify_audit_log")
                        if not audit.get("ok"):
                            raise RuntimeError("Audit verification failed")
                        timings["verify_audit_log"].append(elapsed)
                    replay, _ = call("place_order", approval_id=aid)
                    if replay.get("status") != "REFUSED":
                        raise RuntimeError("Used approval was not refused")
                finally:
                    proc.stdin.close()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
            final_orders = len(store.orders())
            if final_orders != prior_orders + samples:
                raise RuntimeError("Unexpected order count")
            return {
                "prior_orders": prior_orders, "final_orders": final_orders,
                "initial_audit_entries": initial["entries"], "final_audit_entries": audit["entries"],
                "tools": {name: stats(values) for name, values in timings.items()},
            }
        finally:
            if previous is None:
                os.environ.pop("SELLABLE_HOME", None)
            else:
                os.environ["SELLABLE_HOME"] = previous


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--orders", type=int, default=1000, help="Maximum prior orders")
    parser.add_argument("--samples", type=int, default=10, help="Measured pairs per size")
    parser.add_argument("--output", type=Path, default=ROOT / "docs/generated/mcp_benchmark.json")
    args = parser.parse_args()
    if args.orders < 1 or not 1 <= args.samples <= CATALOG[SKU]["stock"]:
        parser.error("orders must be positive and samples must fit the benchmark SKU stock")
    sizes = sorted({n for n in (10, 100, args.orders) if n <= args.orders})
    start = time.perf_counter()
    results = [benchmark(n, args.samples) for n in sizes]
    report = {
        "mode": "offline-simulated-stdio",
        "history": "synthetic prior orders and hash-chained events; setup excluded",
        "python": platform.python_version(), "platform": platform.system(),
        "results": results, "elapsed_seconds": round(time.perf_counter() - start, 3),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for row in results:
        print(f"Prior orders: {row['prior_orders']}")
        for name, result in row["tools"].items():
            print(f"  {name}: p50={result['p50_ms']} ms, p95={result['p95_ms']} ms")
    print(f"Completed in {report['elapsed_seconds']}s; JSON: {args.output}")


if __name__ == "__main__":
    main()
