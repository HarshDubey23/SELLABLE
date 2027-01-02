import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _extract_action_run_script() -> str:
    text = (ROOT / "action.yml").read_text(encoding="utf-8")
    marker = "      run: |\n"
    idx = text.index(marker) + len(marker)
    tail = text[idx:].splitlines()
    lines = []
    for line in tail:
        if line and not line.startswith("        "):
            break
        lines.append(line[8:] if line.startswith("        ") else "")
    return "\n".join(lines)


def test_action_writes_markdown_table_to_step_summary(tmp_path):
    script = _extract_action_run_script()
    summary_file = tmp_path / "summary.md"
    output_file = tmp_path / "output.txt"
    env = {
        **os.environ,
        "GITHUB_WORKSPACE": str(ROOT),
        "GITHUB_ACTION_PATH": str(ROOT),
        "CART_CASE": "examples/cart.json",
        "CART_OUTPUT": "examples/agent-cart.json",
        "GITHUB_STEP_SUMMARY": str(summary_file),
        "GITHUB_OUTPUT": str(output_file),
    }
    proc = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True)
    assert proc.returncode == 0
    logged = json.loads(proc.stdout.strip())
    assert logged["decision"] == "R1_BUDGET"
    summary = summary_file.read_text(encoding="utf-8")
    assert "| Matched | Decision | Total | Items | Audit |" in summary
    assert "| Yes | `R1_BUDGET` | `₹1,190.00` | Pass | Pass |" in summary
    outputs = output_file.read_text(encoding="utf-8")
    assert "matched=true" in outputs
    assert "decision=R1_BUDGET" in outputs
    assert "total_paise=119000" in outputs
