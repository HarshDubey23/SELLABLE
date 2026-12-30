"""Smoke test the offline MCP benchmark CLI."""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/bench_mcp.py"


def test_benchmark_cli(tmp_path):
    user_home = tmp_path / "existing-store"
    user_home.mkdir()
    marker = user_home / "marker.txt"
    marker.write_text("untouched", encoding="utf-8")
    output = tmp_path / "benchmark.json"

    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--orders", "2", "--samples", "2",
         "--output", str(output)],
        cwd=ROOT, env={**os.environ, "SELLABLE_HOME": str(user_home)},
        capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    assert result.returncode == 0, result.stderr
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["mode"] == "offline-simulated-stdio"
    row, = report["results"]
    assert row["prior_orders"] == 2
    assert row["final_orders"] == 4
    assert row["final_audit_entries"] > row["initial_audit_entries"]
    assert set(row["tools"]) == {
        "propose_purchase", "place_order", "verify_audit_log"
    }
    for timings in row["tools"].values():
        assert timings["samples"] == 2
        assert 0 <= timings["p50_ms"] <= timings["p95_ms"]
    assert list(user_home.iterdir()) == [marker]
    assert marker.read_text(encoding="utf-8") == "untouched"
