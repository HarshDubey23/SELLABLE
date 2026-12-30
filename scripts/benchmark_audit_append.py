"""Reproduce the file-backed warm-append benchmark for issue #105.

From the repository root: python scripts/benchmark_audit_append.py
The script uses only disposable, synthetic logs and never invokes payment tools.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mcp_server import store


def seed(count: int) -> bytes:
    previous = store.GENESIS
    lines = []
    for i in range(count):
        body = {"type": "TEST", "value": "aaaa", "ts": 1, "seq": i}
        digest = store._entry_hash(previous, body)
        lines.append(json.dumps({"body": body, "prev": previous, "hash": digest}).encode("utf-8"))
        previous = digest
    return b"\n".join(lines) + (b"\n" if lines else b"")


def measure(data: bytes, count: int) -> float:
    # Reset the log for every sample so both initial entry counts are exact.
    # Seeding, full verification, and correctness checks are outside the timer.
    with tempfile.TemporaryDirectory(prefix="sellable-audit-bench-") as directory:
        os.environ["SELLABLE_HOME"] = directory
        path = Path(directory) / "audit.jsonl"
        path.write_bytes(data)
        before = store.verify_audit()
        if not before["ok"] or before["entries"] != count:
            raise RuntimeError(f"invalid benchmark seed: {before}")
        start = time.perf_counter_ns()
        entry = store.append_audit({"type": "BENCHMARK", "value": "aaaa"})
        elapsed_ms = (time.perf_counter_ns() - start) / 1_000_000
        after = store.verify_audit()
        if (not after["ok"] or after["entries"] != count + 1
                or entry["body"]["seq"] != count or entry["prev"] != before["head"]
                or entry["hash"] != after["head"]):
            raise RuntimeError(f"invalid audit after append: {after}")
        return elapsed_ms


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--entries", type=int, default=8000)
    parser.add_argument("--samples", type=int, default=25)
    parser.add_argument("--require-limit", action="store_true",
                        help="exit with status 1 if the median ratio exceeds 2x")
    args = parser.parse_args()
    if args.entries < 1 or args.samples < 1:
        parser.error("entries and samples must be positive")

    data = {0: b"", args.entries: seed(args.entries)}
    timings: dict[int, list[float]] = {count: [] for count in data}
    original_home = os.environ.get("SELLABLE_HOME")
    try:
        # Alternate starting order to reduce systematic timing bias.
        for sample in range(args.samples):
            counts = list(data) if sample % 2 == 0 else list(reversed(data))
            for count in counts:
                timings[count].append(measure(data[count], count))
    finally:
        if original_home is None:
            os.environ.pop("SELLABLE_HOME", None)
        else:
            os.environ["SELLABLE_HOME"] = original_home

    print(f"{platform.system()} {platform.machine()}, Python {platform.python_version()}")
    print(f"{args.samples} independent samples per size; append only, median wall-clock time.")
    medians = {count: statistics.median(values) for count, values in timings.items()}
    for count, values in timings.items():
        print(f"entries={count:5d} bytes={len(data[count]):8d} "
              f"median={medians[count]:.4f} ms "
              f"min={min(values):.4f} ms max={max(values):.4f} ms")
    ratio = medians[args.entries] / medians[0]
    passed = ratio <= 2
    print(f"ratio={ratio:.2f}x; 2x target: {'PASS' if passed else 'NOT MET'}")
    return int(args.require_limit and not passed)


if __name__ == "__main__":
    raise SystemExit(main())
