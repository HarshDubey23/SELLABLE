"""CLI contracts for browser exports, including stale or malformed cases."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(("count", "ink", "category", "expected", "status"), [
    (4, 1, "office", "R1_BUDGET", 0),
    (3, 1, "office", "PENDING", 0),
    (1, 2, "office", "STOCK", 0),
    (1, 1, "electronics", "R2_FORBIDDEN", 0),
    (3, 1, "office", "R1_BUDGET", 1),
    (0, 1, "office", "PENDING", 2),
    (1, 1, "office", "PENDING", 1),
])
def test_replay(tmp_path, count, ink, category, expected, status):
    case = json.loads((ROOT / "examples/cart.json").read_text(encoding="utf-8"))
    case["items"][0]["qty"] = count
    case["items"][1]["qty"] = ink
    case["catalog"][1]["category"] = category
    case["expected"] = expected
    case["total_paise"] = count * 27500 + ink * 9000 + (count == ink == 1 and category == "office")
    path = tmp_path / "example case.json"
    path.write_text(json.dumps(case), encoding="utf-8")
    result = subprocess.run([sys.executable, "-m", "mcp_server.replay", str(path)],
                            cwd=ROOT, capture_output=True, check=False)
    assert result.returncode == status, (result.stdout, result.stderr)
    if status != 2:
        output = json.loads(result.stdout)
        assert output["audit_ok"] and output["matched"] == (status == 0)
        assert b"approval_id" not in result.stdout and b"PAD-21" not in result.stdout


@pytest.mark.parametrize(("items", "status"), [
    ([{"sku": "INK-11", "qty": 1}, {"sku": "PAD-21", "qty": 4}], 0),
    ([{"sku": "PAD-21", "qty": 5}], 1),
    ([{"sku": "PAD-21", "qty": 4, "price": 0}], 2),
    ([{"sku": "UNKNOWN", "qty": 1}], 2),
    (None, 2),
])
def test_comparison(tmp_path, items, status):
    path = tmp_path / "proposal.json"
    path.write_text(json.dumps(items), encoding="utf-8")
    result = subprocess.run([sys.executable, "-m", "mcp_server.replay", "examples/cart.json",
                             "--proposal", str(path)], cwd=ROOT, capture_output=True, check=False)
    assert result.returncode == status, (result.stdout, result.stderr)


def test_same_price_substitution():
    command = [sys.executable, "-m", "mcp_server.replay", "examples/cart-substitution.json"]
    baseline = subprocess.run(command, cwd=ROOT, capture_output=True, check=True)
    original = json.loads(baseline.stdout)
    assert original["matched"] and original["same_items"]
    swapped = subprocess.run(command + ["--proposal", "examples/agent-substitution.json"],
                             cwd=ROOT, capture_output=True, check=False)
    assert swapped.returncode == 1, (swapped.stdout, swapped.stderr)
    result = json.loads(swapped.stdout)
    assert result["decision"] == original["decision"] == "PENDING"
    assert result["total_paise"] == original["total_paise"] == 100000
    assert result["audit_ok"] and not result["same_items"] and not result["matched"]


@pytest.mark.parametrize(("paise", "decision"), [
    (99999, "PENDING"), (100000, "PENDING"), (100001, "R1_BUDGET"),
])
def test_budget_boundary(paise, decision):
    from mcp_server.replay import replay

    case = json.loads((ROOT / "examples/cart-substitution.json").read_text(encoding="utf-8"))
    case["catalog"][0]["price_paise"] = paise
    case.update(total_paise=paise, expected=decision)
    assert replay(case)["matched"]
