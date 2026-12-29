"""Real user-side CLI tests with an isolated store and synthetic missions."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from apps.api.gateway.types import canonical_json, signed_fields
from mcp_server import store

ROOT = Path(__file__).resolve().parents[2]


def cli(home, *args):
    return subprocess.run([sys.executable, "-m", "mcp_server.server", "mission", "new", *args],
                          cwd=ROOT, env={**os.environ, "SELLABLE_HOME": str(home),
                                         "PYTHONPATH": str(ROOT)},
                          capture_output=True, text=True, encoding="utf-8", timeout=20)


def write_mission(tmp_path, text):
    path = tmp_path / "reviewed mission.json"
    path.write_text(text, encoding="utf-8")
    return str(path)


def signed_record(home, result):
    assert result.returncode == 0, result.stderr
    mid = json.loads(result.stdout)["mission_id"]
    record = json.loads((home / "missions.json").read_text(encoding="utf-8"))[mid]
    # The newly created synthetic key and actual signed record authenticate.
    assert store.verify_fn((home / "key").read_bytes())(
        canonical_json(signed_fields(store.mission_obj(record))), record["signature"])
    assert (home / "audit.jsonl").exists()
    return record


@pytest.mark.parametrize("contents, flags", [
    ('{"budget_inr":2000.55,"categories":[" Books ","stationery","books"],'
     '"forbid":["electronics","electronics"],"hours":0.5,"intent":"Buy a fixture",'
     '"max_item_price_inr":699.95,"confirm_over_inr":1000.01}',
     ["--budget", "2000.55", "--category", " Books ", "--category", "stationery",
      "--category", "books", "--forbid", "electronics", "--forbid", "electronics",
      "--hours", "0.5", "--intent", "Buy a fixture", "--max-item-price", "699.95",
      "--confirm-over", "1000.01"]),
    ('{"budget_inr":100,"categories":["books"]}', ["--budget", "100", "--category", "books"]),
    ('{"budget_inr":1.01,"categories":["books"],"intent":" "}',
     ["--budget", "1.01", "--category", "books", "--intent", " "]),
    ('\ufeff{"budget_inr":1000,"categories":["books"],"confirm_over_inr":500.25}',
     ["--budget", "1000", "--category", "books", "--confirm-over", "500.25"]),
    ('{"budget_inr":1000,"categories":["books"],"max_item_price_inr":400.99}',
     ["--budget", "1000", "--category", "books", "--max-item-price", "400.99"]),
])
def test_file_signs_same_policy_as_flags(tmp_path, contents, flags):
    path = write_mission(tmp_path, contents)
    file_home, flag_home = tmp_path / "file", tmp_path / "flags"
    file_rec = signed_record(file_home, cli(file_home, "--from", path))
    flag_rec = signed_record(flag_home, cli(flag_home, *flags))
    # Unique IDs and timestamps are expected. The lifetime and policy match.
    assert abs((file_rec["expires_at"] - file_rec["created_at"])
               - (flag_rec["expires_at"] - flag_rec["created_at"])) <= 1
    for rec in (file_rec, flag_rec):
        for key in ("mission_id", "signature", "created_at", "expires_at"):
            rec.pop(key)
    assert file_rec == flag_rec


@pytest.mark.parametrize("contents, expected", [
    ('{"budget_inr":100,"categories":["books"],"surprise":true}', "unknown key(s): 'surprise'"),
    ('{"budget_inr":100,"budget_inr":900,"categories":["books"]}', "duplicate key"),
    ('{"budget_inr":100}', "missing required key(s): categories"),
    ('{"categories":["books"]}', "missing required key(s): budget_inr"),
    ('[]', "expected a JSON object"),
    ('{', "Expecting"),
    ('{"budget_inr":true,"categories":["books"]}', "budget_inr must be a finite JSON number"),
    ('{"budget_inr":"100","categories":["books"]}', "budget_inr must be a finite JSON number"),
    ('{"budget_inr":NaN,"categories":["books"]}', "budget_inr must be a finite JSON number"),
    ('{"budget_inr":Infinity,"categories":["books"]}', "budget_inr must be a finite JSON number"),
    ('{"budget_inr":100,"categories":["books"],"max_item_price_inr":true}', "max_item_price_inr"),
    ('{"budget_inr":100,"categories":["books"],"confirm_over_inr":false}', "confirm_over_inr"),
    ('{"budget_inr":100,"categories":["books"],"max_item_price_inr":NaN}', "max_item_price_inr"),
    ('{"budget_inr":100,"categories":["books"],"confirm_over_inr":Infinity}', "confirm_over_inr"),
    ('{"budget_inr":100,"categories":["books"],"max_item_price_inr":null}', "max_item_price_inr"),
    ('{"budget_inr":100,"categories":["books"],"confirm_over_inr":"10"}', "confirm_over_inr"),
    ('{"budget_inr":100,"categories":["books"],"max_item_price_inr":0}', "max_item_price_inr"),
    ('{"budget_inr":100,"categories":["books"],"confirm_over_inr":0.001}', "confirm_over_inr"),
    ('{"budget_inr":100,"categories":["books"],"max_item_price_inr":1,"max_item_price_inr":10}',
     "duplicate key 'max_item_price_inr'"),
    ('{"budget_inr":0.001,"categories":["books"]}', "budget_inr must be"),
    ('{"budget_inr":0,"categories":["books"]}', "--budget must be"),
    ('{"budget_inr":1000000000.01,"categories":["books"]}', "--budget must be between"),
    ('{"budget_inr":100,"categories":[]}', "categories must be a nonempty list"),
    ('{"budget_inr":100,"categories":"books"}', "categories must be"),
    ('{"budget_inr":100,"categories":[false]}', "categories must be"),
    ('{"budget_inr":100,"categories":["no-such-category"]}', "unknown category"),
    ('{"budget_inr":100,"categories":["books"],"forbid":["Books"]}', "both allowed and forbidden"),
    ('{"budget_inr":100,"categories":["books"],"forbid":null}', "forbid must be"),
    ('{"budget_inr":100,"categories":["books"],"hours":false}', "hours must be a finite JSON number"),
    ('{"budget_inr":100,"categories":["books"],"hours":Infinity}', "hours must be a finite JSON number"),
    ('{"budget_inr":100,"categories":["books"],"hours":721}', "--hours must be between"),
    ('{"budget_inr":100,"categories":["books"],"hours":0.0001}', "--hours must be at least"),
    ('{"budget_inr":100,"categories":["books"],"intent":[]}', "intent must be a string"),
    ('{"budget_inr":100,"categories":["books"],"intent":"' + "x" * 501 + '"}', "--intent must be at most"),
    ('{"budget_inr":100,"categories":["books"],"intent":"\\ud800"}', "intent must contain valid Unicode"),
])
def test_bad_file_does_not_touch_store(tmp_path, contents, expected):
    path = write_mission(tmp_path, contents)
    home = tmp_path / "store"
    result = cli(home, "--from", path)
    assert result.returncode == 2 and expected in result.stderr, result.stderr
    assert "Traceback" not in result.stderr
    assert Path(path).name in result.stderr
    assert not home.exists()


@pytest.mark.parametrize("flags", [
    ["--budget", "100"], ["--category", "books"], ["--forbid", "electronics"],
    ["--hours", "24"], ["--intent", ""], ["--confirm-over", "500"],
    ["--max-item-price", "100"],
])
def test_file_and_flags_are_mutually_exclusive_even_for_defaults(tmp_path, flags):
    path = write_mission(tmp_path, '{"budget_inr":100,"categories":["books"]}')
    home = tmp_path / "store"
    for args in (["--from", path, *flags], [*flags, "--from", path]):
        result = cli(home, *args)
        assert result.returncode == 2 and "cannot be mixed" in result.stderr, result.stderr
        assert not home.exists()


def test_missing_invalid_and_repeated_files_are_refused(tmp_path):
    home = tmp_path / "store"
    invalid = tmp_path / "invalid.json"
    invalid.write_bytes(b"\xff\xfe")
    path = write_mission(tmp_path, '{"budget_inr":100,"categories":["books"]}')
    for args in (["--from", str(tmp_path / "missing.json")], ["--from", str(invalid)],
                 ["--from", str(tmp_path)], ["--from", path, "--from", path]):
        result = cli(home, *args)
        assert result.returncode == 2 and "--from" in result.stderr, result.stderr
        assert "Traceback" not in result.stderr
        assert not home.exists()


def test_rejected_file_preserves_existing_store(tmp_path):
    home = tmp_path / "store"
    signed_record(home, cli(home, "--budget", "100", "--category", "books"))
    before = {p.name: p.read_bytes() for p in home.iterdir() if p.is_file()}
    path = write_mission(tmp_path, '{"budget_inr":100,"categories":["books"],"confirm_over_inr":false}')
    result = cli(home, "--from", path)
    assert result.returncode == 2 and "confirm_over_inr" in result.stderr
    assert Path(path).name in result.stderr
    assert {p.name: p.read_bytes() for p in home.iterdir() if p.is_file()} == before


@pytest.mark.parametrize("field, text, diagnostic", [
    ("key", "x\x1b[2JSigned", "unknown key(s): 'x\\x1b[2JSigned'"),
    ("key", "\ud800", "unknown key(s): '\\ud800'"),
    ("categories", "x\x1b[2JSigned", "unknown category 'x\\x1b[2JSigned'"),
    ("forbid", "x\x1b[2JSigned", "unknown category 'x\\x1b[2JSigned'"),
    ("categories", "\ud800", "categories must contain valid Unicode strings"),
])
def test_untrusted_file_diagnostics_are_escaped(tmp_path, field, text, diagnostic):
    payload = {"budget_inr": 100, "categories": ["books"]}
    if field == "key":
        payload[text] = 1
    else:
        payload[field] = [text]
    path = write_mission(tmp_path, json.dumps(payload))
    home = tmp_path / "store"
    result = cli(home, "--from", path)
    assert result.returncode == 2, result.stderr
    assert diagnostic in result.stderr
    assert "\x1b" not in result.stderr
    assert "Traceback" not in result.stderr
    assert Path(path).name in result.stderr
    assert not home.exists()


def test_schema_does_not_reject_valid_fractional_rupees(tmp_path):
    money_keys = ("budget_inr", "max_item_price_inr", "confirm_over_inr")
    schema = json.loads((ROOT / "docs" / "mission.schema.json").read_text(encoding="utf-8"))
    assert all("multipleOf" not in schema["properties"][key] for key in money_keys)
    path = write_mission(tmp_path, json.dumps({
        "budget_inr": 19.99, "categories": ["books"],
        "max_item_price_inr": 19.99, "confirm_over_inr": 19.99,
    }))
    home = tmp_path / "store"
    record = signed_record(home, cli(home, "--from", path))
    assert record["budget_paise"] == 1999
    assert record["max_item_price_paise"] == 1999
    assert record["confirm_over_paise"] == 1999


@pytest.mark.parametrize("key", ["budget_inr", "max_item_price_inr", "confirm_over_inr"])
def test_cli_still_rejects_fractional_paise(tmp_path, key):
    payload = {"budget_inr": 100, "categories": ["books"], key: 19.999}
    path = write_mission(tmp_path, json.dumps(payload))
    home = tmp_path / "store"
    result = cli(home, "--from", path)
    assert result.returncode == 2 and key in result.stderr, result.stderr
    assert not home.exists()
