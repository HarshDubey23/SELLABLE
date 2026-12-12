"""Exercise the public CLI and the real policy engine without a live store."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from mcp_server.cart_check import check

ROOT = Path(__file__).resolve().parents[2]
EX = ROOT / "examples" / "cart-check"
BASE = EX / "current.csv"
CASES = EX / "cases.json"


def cli(tmp_path, *args):
    home = tmp_path / "private"
    result = subprocess.run(
        [sys.executable, "-m", "mcp_server.server", "check", str(BASE), *args],
        cwd=ROOT,
        capture_output=True,
        encoding="utf-8",
        timeout=30,
        env={**os.environ, "SELLABLE_HOME": str(home)},
    )
    assert not home.exists()
    return result


def test_decisions_and_determinism(tmp_path):
    result = cli(tmp_path, CASES, "--json")
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report == check(BASE, CASES)
    assert report["failed"] == 0
    assert [r["actual"] for r in report["cases"]] == [
        "APPROVE",
        "APPROVE",
        "R1_BUDGET",
        "R2_FORBIDDEN",
        "R5_SCOPE",
    ]
    assert "approval_id" not in result.stdout


def test_changed_catalog(tmp_path):
    out = tmp_path / "my report.html"
    result = cli(tmp_path, CASES, "--compare", EX / "next.csv", "--json", "--html", out)
    assert result.returncode == 1, result.stderr
    report = json.loads(result.stdout)
    assert report["changed"] == report["failed"] == 1
    kit = report["cases"][0]
    assert kit["baseline"]["total_paise"] == 36400
    assert kit["total_paise"] == 38400 and kit["actual"] == "R1_BUDGET"
    assert "INR 19.00 over" in out.read_text(encoding="utf-8")
    assert "1 x BOOK  +INR 20.00" in out.read_text(encoding="utf-8")
    assert report["cases"][2]["item_changes"][0]["delta_paise"] == 4000


def test_category_change_without_price_change(tmp_path):
    candidate = tmp_path / "changed.csv"
    candidate.write_text(BASE.read_text().replace("BOOK,books", "BOOK,other"))
    kit = check(BASE, CASES, candidate)["cases"][0]
    assert kit["actual"] == "R5_SCOPE"
    assert kit["item_changes"][0]["delta_paise"] == 0


def test_html_escapes_user_content_and_preserves_existing_files(tmp_path):
    cases = tmp_path / "cases.json"
    data = json.loads(CASES.read_text())
    data[0]["name"] = "<b>test</b>"
    cases.write_text(json.dumps(data))
    out = tmp_path / "output.html"
    assert cli(tmp_path, cases, "--html", out).returncode == 0
    text = out.read_text(encoding="utf-8")
    assert "&lt;b&gt;test&lt;/b&gt;" in text
    assert cli(tmp_path, CASES, "--html", out).returncode == 2
    assert out.read_text(encoding="utf-8") == text


@pytest.mark.parametrize(
    "bad",
    [
        {"limit_paise": True},
        {"limit_paise": 0},
        {"allow": []},
        {"items": []},
        {"items": [{"sku": "BOOK", "qty": 0}]},
        {"items": [{"sku": "BOOK", "qty": 1.5}]},
        {"items": [{"sku": "BOOK", "qty": 1, "price_paise": 50}]},
        {"items": [{"sku": "UNKNOWN", "qty": 1}]},
        {"expect": "REJECT"},
        {"extra": "unexpected"},
    ],
)
def test_bad_cases(tmp_path, bad):
    sample = json.loads(CASES.read_text())[0]
    path = tmp_path / "cases.json"
    path.write_text(json.dumps([sample | bad]))
    with pytest.raises(ValueError, match="case 1"):
        check(BASE, path)


def test_bad_data_is_not_a_passing_run(tmp_path):
    broken = tmp_path / "bad.csv"
    broken.write_text(BASE.read_text() + "\nBOOK,books,123\n")
    result = cli(tmp_path, CASES, "--compare", broken)
    assert result.returncode == 2
    assert "duplicate SKU" in result.stderr and "Traceback" not in result.stderr
