"""Exercise the installed command's entry point with private, local fixtures."""
import json
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree

import pytest

from mcp_server.replay import main

SAMPLE = Path(__file__).resolve().parents[2] / "examples/cart.json"


def test_documented_folder_command():
    result = subprocess.run(
        [sys.executable, "-m", "mcp_server.replay", "examples/cart-cases"],
        cwd=SAMPLE.parents[1], capture_output=True, check=True,
    )
    at_limit, over, summary = map(json.loads, result.stdout.splitlines())
    assert (at_limit["decision"], at_limit["total_paise"]) == ("PENDING", 100000)
    assert (over["decision"], over["total_paise"]) == ("R1_BUDGET", 100001)
    assert summary == {"summary": {"matched": 2, "failed": 0}}


def invoke(monkeypatch, capsys, *args):
    monkeypatch.setattr("sys.argv", ["replay.py", *map(str, args)])
    try:
        status = main()
    except SystemExit as exc:
        status = exc.code
    out, err = capsys.readouterr()
    return status, [json.loads(line) for line in out.splitlines()], err


def test_folder_reports_every_case_in_order(tmp_path, monkeypatch, capsys):
    cart = json.loads(SAMPLE.read_text(encoding="utf-8"))
    (tmp_path / "c.json").write_text(json.dumps(cart), encoding="utf-8")
    (tmp_path / "b.json").write_text('{"secret":', encoding="utf-8")
    cart["total_paise"] += 1
    (tmp_path / "a.json").write_text(json.dumps(cart), encoding="utf-8")
    (tmp_path / "notes.txt").touch()
    (tmp_path / "nested").mkdir()
    (tmp_path / "nested" / "ignored.json").touch()
    status, rows, err = invoke(monkeypatch, capsys, tmp_path)
    assert status == 1
    assert "nested" in err
    assert "subfolders are not read" in err
    assert [r["file"] for r in rows[:-1]] == ["a.json", "b.json", "c.json"]
    assert not rows[0]["matched"] and rows[0]["audit_ok"]
    assert "invalid JSON" in rows[1]["error"]
    assert rows[2]["matched"] and rows[2]["audit_ok"]
    assert rows[-1] == {"summary": {"matched": 1, "failed": 2}}
    assert "secret" not in str(rows) and "PAD-21" not in str(rows)


def test_folder_matches_and_preserves_single_file_contract(tmp_path, monkeypatch, capsys):
    (tmp_path / "case one.json").write_bytes(SAMPLE.read_bytes())
    status, single, err = invoke(monkeypatch, capsys, SAMPLE)
    assert status == 0 and len(single) == 1 and not err
    assert "file" not in single[0]
    status, rows, err = invoke(monkeypatch, capsys, tmp_path)
    assert status == 0 and not err
    assert rows == [{"file": "case one.json", **single[0]}, {"summary": {"matched": 1, "failed": 0}}]


@pytest.mark.parametrize(("content", "message"), [
    (None, "cannot read"),
    (b'{\n"private":}', "line 2, column 11"),
    (b'{"private":true}', "invalid cart fixture"),
    pytest.param(b" " * 131073, "128 KiB", id="oversized"),
])
def test_single_file_diagnostics(tmp_path, monkeypatch, capsys, content, message):
    path = tmp_path / "case.json"
    if content is not None:
        path.write_bytes(content)
    status, rows, err = invoke(monkeypatch, capsys, path)
    assert status == 2 and not rows
    assert "sellable-replay: error:" in err and message in err
    assert "private" not in err


def test_empty_directory_and_ambiguous_proposal(tmp_path, monkeypatch, capsys):
    status, rows, err = invoke(monkeypatch, capsys, tmp_path)
    assert status == 2 and not rows and "no .json fixtures" in err
    status, rows, err = invoke(monkeypatch, capsys, tmp_path, "--proposal", SAMPLE)
    assert status == 2 and not rows and "single fixture" in err


def test_folder_explains_each_case(tmp_path, monkeypatch, capsys):
    cart = json.loads(SAMPLE.read_text(encoding="utf-8"))
    (tmp_path / "a.json").write_text(json.dumps(cart), encoding="utf-8")
    (tmp_path / "b.json").write_text(json.dumps({**cart, "expected": "PENDING"}), encoding="utf-8")
    (tmp_path / "c.json").write_text("{", encoding="utf-8")
    status, rows, err = invoke(monkeypatch, capsys, tmp_path, "--explain")
    assert status == 1 and not err
    assert [r.get("mismatches") for r in rows] == [[], ["decision"], None, None]
    assert rows[2]["error"] and rows[3] == {"summary": {"matched": 1, "failed": 2}}


def test_folder_runs_mixed_case_json_extensions(tmp_path, monkeypatch, capsys):
    cart = json.loads(SAMPLE.read_text(encoding="utf-8"))
    (tmp_path / "good.json").write_text(json.dumps(cart), encoding="utf-8")
    (tmp_path / "ok.Json").write_text(json.dumps(cart), encoding="utf-8")
    cart["total_paise"] += 1
    (tmp_path / "bad.JSON").write_text(json.dumps(cart), encoding="utf-8")
    (tmp_path / "notes.TXT").write_text("ignore", encoding="utf-8")

    status, rows, err = invoke(monkeypatch, capsys, tmp_path)
    assert status == 1 and not err
    assert [r["file"] for r in rows[:-1]] == ["bad.JSON", "good.json", "ok.Json"]
    assert not rows[0]["matched"]
    assert rows[1]["matched"] and rows[2]["matched"]
    assert rows[-1] == {"summary": {"matched": 2, "failed": 1}}

    only_upper = tmp_path / "upper"
    only_upper.mkdir()
    (only_upper / "A.JSON").write_bytes(SAMPLE.read_bytes())
    status, rows, err = invoke(monkeypatch, capsys, only_upper)
    assert status == 0 and not err
    assert [r["file"] for r in rows[:-1]] == ["A.JSON"]
    assert rows[-1] == {"summary": {"matched": 1, "failed": 0}}


@pytest.mark.parametrize(("path", "value", "message"), [
    (("budget_inr",), ..., "missing field: budget_inr"),
    (("PRIVATE_NOTE",), "PRIVATE_VALUE", "unexpected field"),
    (("budget_inr",), "PRIVATE_VALUE", "budget_inr must be"),
    (("expected",), "PRIVATE_VALUE", "expected must be"),
    (("catalog",), [], "catalog must contain"),
    (("catalog", 0, "price_paise"), "PRIVATE_VALUE", "catalog, row 1: price_paise"),
    (("items", 0, "sku"), "PRIVATE_VALUE", "items, row 1: sku"),
    (("items", 0, "qty"), 0, "items, row 1: qty"),
    (("allowed",), "PRIVATE_VALUE", "allowed must name a category"),
    (("schema",), "PRIVATE_VALUE", "schema must be"),
    (("total_paise",), False, "total_paise must be"),
    (("catalog", 0, "stock"), -1, "catalog, row 1: stock"),
    (("catalog", 0, "category"), " ", "catalog, row 1: category"),
    (("catalog", 0, "sku"), "PRIVATE VALUE", "catalog, row 1: invalid sku"),
    (("catalog", 0, "PRIVATE_NOTE"), "PRIVATE_VALUE", "catalog, row 1: unexpected field"),
    (("items", 0, "qty"), ..., "items, row 1: missing field: qty"),
    (("items", 0, "sku"), ["PRIVATE_VALUE"], "items, row 1: sku"),
    (("items", 0, "qty"), True, "items, row 1: qty"),
])
def test_replay_field_diagnostics(tmp_path, monkeypatch, capsys, path, value, message):
    cart = json.loads(SAMPLE.read_text(encoding="utf-8"))
    target = cart
    for key in path[:-1]:
        target = target[key]
    if value is ...:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    fixture = tmp_path / "case.json"
    fixture.write_text(json.dumps(cart), encoding="utf-8")
    status, rows, err = invoke(monkeypatch, capsys, fixture)
    assert status == 2 and not rows
    assert message in err
    assert "PRIVATE_VALUE" not in err and "PRIVATE_NOTE" not in err


def test_replay_folder_field_diagnostics(tmp_path, monkeypatch, capsys):
    cart = json.loads(SAMPLE.read_text(encoding="utf-8"))
    (tmp_path / "good.json").write_text(json.dumps(cart), encoding="utf-8")
    cart["items"][0]["sku"] = "PRIVATE_VALUE"
    (tmp_path / "bad.json").write_text(json.dumps(cart), encoding="utf-8")
    status, rows, err = invoke(monkeypatch, capsys, tmp_path)
    assert status == 1 and not err
    assert "items, row 1: sku" in rows[0]["error"]
    assert "PRIVATE_VALUE" not in str(rows)
    assert rows[1]["matched"] and rows[1]["audit_ok"]
    assert rows[-1] == {"summary": {"matched": 1, "failed": 1}}


@pytest.mark.parametrize("field", ["catalog", "items"])
def test_replay_duplicate_sku_diagnostic(tmp_path, monkeypatch, capsys, field):
    cart = json.loads(SAMPLE.read_text(encoding="utf-8"))
    entries = cart[field]
    entries.append(dict(entries[0]))
    fixture = tmp_path / "case.json"
    fixture.write_text(json.dumps(cart), encoding="utf-8")
    status, rows, err = invoke(monkeypatch, capsys, fixture)
    assert status == 2 and not rows
    assert f"{field}, row {len(entries)}" in err and "sku" in err
    assert entries[0]["sku"] not in err


def test_replay_proposal_field_diagnostics(tmp_path, monkeypatch, capsys):
    proposal = tmp_path / "proposal.json"
    proposal.write_text(json.dumps([{"sku": "PRIVATE_VALUE", "qty": 1}]), encoding="utf-8")
    status, rows, err = invoke(monkeypatch, capsys, SAMPLE, "--proposal", proposal)
    assert status == 2 and not rows
    assert "proposal, row 1: sku" in err and "PRIVATE_VALUE" not in err



def test_junit_mixed_results(tmp_path, monkeypatch, capsys):
    cart = json.loads(SAMPLE.read_text(encoding="utf-8"))
    (tmp_path / "a & valid.json").write_text(json.dumps(cart), encoding="utf-8")
    cart["total_paise"] += 1
    (tmp_path / "b.json").write_text(json.dumps(cart), encoding="utf-8")
    (tmp_path / "c.json").write_text('{"PRIVATE_VALUE":', encoding="utf-8")
    report = tmp_path / "report.xml"

    baseline = invoke(monkeypatch, capsys, tmp_path)
    status, rows, err = invoke(monkeypatch, capsys, tmp_path, "--junit", report)
    assert (status, rows, err) == baseline
    assert status == 1

    suite = ElementTree.parse(report).getroot()
    assert suite.tag == "testsuite"
    assert suite.attrib["tests"] == "3"
    assert suite.attrib["failures"] == "1"
    assert suite.attrib["errors"] == "1"
    good, mismatch, invalid = suite.findall("testcase")
    assert good.attrib["name"] == "a & valid.json"
    assert good.find("failure") is None and good.find("error") is None
    assert mismatch.attrib["name"] == "b.json"
    assert mismatch.find("failure") is not None
    assert invalid.attrib["name"] == "c.json"
    assert invalid.find("error") is not None
    xml = report.read_text(encoding="utf-8")
    assert "a &amp; valid.json" in xml
    assert "PRIVATE_VALUE" not in xml and "PAD-21" not in xml


def test_junit_all_pass(tmp_path, monkeypatch, capsys):
    (tmp_path / "ok.json").write_bytes(SAMPLE.read_bytes())
    report = tmp_path / "report.xml"
    status, rows, err = invoke(monkeypatch, capsys, tmp_path, "--junit", report)
    assert status == 0 and not err
    assert rows[-1] == {"summary": {"matched": 1, "failed": 0}}
    suite = ElementTree.parse(report).getroot()
    assert suite.attrib["tests"] == "1"
    assert suite.attrib["failures"] == suite.attrib["errors"] == "0"


def test_junit_write_failure(tmp_path, monkeypatch, capsys):
    (tmp_path / "ok.json").write_bytes(SAMPLE.read_bytes())
    report = tmp_path / "missing" / "report.xml"
    status, rows, err = invoke(monkeypatch, capsys, tmp_path, "--junit", report)
    assert status == 2 and "JUnit" in err
    assert "Traceback" not in err and not report.exists()


def test_junit_requires_folder(tmp_path, monkeypatch, capsys):
    report = tmp_path / "report.xml"
    status, rows, err = invoke(monkeypatch, capsys, SAMPLE, "--junit", report)
    assert status == 2 and "directory" in err
    assert not rows and not report.exists()


def test_junit_does_not_overwrite_fixture(tmp_path, monkeypatch, capsys):
    fixture = tmp_path / "case.json"
    fixture.write_bytes(SAMPLE.read_bytes())
    before = fixture.read_bytes()
    status, rows, err = invoke(monkeypatch, capsys, tmp_path, "--junit", fixture)
    assert status == 2 and "overwrite a fixture" in err
    assert fixture.read_bytes() == before


def test_junit_and_explain_together(tmp_path, monkeypatch, capsys):
    cart = json.loads(SAMPLE.read_text(encoding="utf-8"))
    (tmp_path / "a.json").write_text(json.dumps(cart), encoding="utf-8")
    cart["total_paise"] += 1
    (tmp_path / "b.json").write_text(json.dumps(cart), encoding="utf-8")
    (tmp_path / "c.json").write_text("{", encoding="utf-8")
    plain, explained = tmp_path / "plain.xml", tmp_path / "explained.xml"

    invoke(monkeypatch, capsys, tmp_path, "--junit", plain)
    status, rows, err = invoke(monkeypatch, capsys, tmp_path, "--junit", explained, "--explain")
    assert status == 1 and not err
    assert rows[0]["mismatches"] == [] and rows[1]["mismatches"] == ["total_paise"]
    assert "error" in rows[2] and "mismatches" not in rows[2]
    assert rows[-1] == {"summary": {"matched": 1, "failed": 2}}
    # The names go to the JSON lines only: the report is the same with and without --explain.
    assert explained.read_bytes() == plain.read_bytes()


@pytest.mark.parametrize("subfolders", [
    (),
    ("nested",),
    ("empty",),
    (".git",),
    ("nested", "empty", ".git"),
])
def test_folder_warns_about_skipped_subfolders(
    tmp_path, monkeypatch, capsys, subfolders
):
    (tmp_path / "case.json").write_bytes(SAMPLE.read_bytes())
    report = tmp_path / "report.xml"

    status, baseline, err = invoke(
        monkeypatch, capsys, tmp_path, "--junit", report
    )
    assert status == 0 and not err
    baseline_xml = report.read_bytes()

    for name in subfolders:
        folder = tmp_path / name
        folder.mkdir()
        if name != "empty":
            (folder / "ignored.json").write_text(
                "{", encoding="utf-8"
            )

    status, rows, err = invoke(
        monkeypatch, capsys, tmp_path, "--junit", report
    )

    assert status == 0
    assert rows == baseline
    assert report.read_bytes() == baseline_xml
    assert rows[-1] == {"summary": {"matched": 1, "failed": 0}}

    visible = [name for name in subfolders if not name.startswith(".")]
    if visible:
        assert "subfolders are not read" in err
        assert len(err.splitlines()) == 1
        for name in visible:
            assert name in err
    else:
        assert not err

    assert ".git" not in err
