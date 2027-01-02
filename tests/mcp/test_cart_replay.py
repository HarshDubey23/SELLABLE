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


def test_replay_keeps_fixture_catalog_and_database_local(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from mcp_server import replay, server, store

    case = json.loads((ROOT / "examples/cart.json").read_text(encoding="utf-8"))
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    catalog = server.CATALOG
    propose = server.tool_propose_purchase

    def check_during_replay(mid, items):
        assert store.database.get() is not None
        assert store.home() != tmp_path
        assert server.CATALOG is catalog
        with ThreadPoolExecutor(max_workers=1) as pool:
            assert pool.submit(store.home).result() == tmp_path
            assert pool.submit(server.tool_get_product, "XKIDS-001").result()["sku"] == "XKIDS-001"
        return propose(mid, items)

    monkeypatch.setattr(server, "tool_propose_purchase", check_during_replay)
    assert replay.replay(case)["matched"]
    assert store.database.get() is None and store.home() == tmp_path
    assert server.tool_get_product("XKIDS-001")["sku"] == "XKIDS-001"


@pytest.mark.parametrize("text", [
    '{"schema": "a", "schema": "b"}',
    '{"items": [{"sku": "PAD-21", "qty": 50, "qty": 4}]}',
    '[{"sku": "PAD-21", "qty": 50, "qty": 4}]',
])
def test_duplicate_keys_are_rejected(tmp_path, text):
    from mcp_server.replay import InputError, read_json

    path = tmp_path / "duplicate.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(InputError, match="duplicate key"):
        read_json(path)


EXPLAINED = [
    # a changed quantity also moves the total away from the baseline
    ({}, [{"sku": "PAD-21", "qty": 5}, {"sku": "INK-11", "qty": 1}], ["same_items", "total_paise"]),
    ({"expected": "PENDING"}, None, ["decision"]),
    ({"total_paise": 1}, None, ["total_paise"]),
    ({"expected": "PENDING", "total_paise": 1}, [{"sku": "PAD-21", "qty": 5}],
     ["same_items", "decision", "total_paise"]),
    ({}, None, []),
]


@pytest.mark.parametrize(("changes", "proposal", "mismatches"), EXPLAINED)
def test_explain_names_the_failed_comparisons(tmp_path, changes, proposal, mismatches):
    case = json.loads((ROOT / "examples/cart.json").read_text(encoding="utf-8"))
    path = tmp_path / "case.json"
    path.write_text(json.dumps({**case, **changes}), encoding="utf-8")
    command = [sys.executable, "-m", "mcp_server.replay", str(path)]
    if proposal is not None:
        (tmp_path / "proposal").write_text(json.dumps(proposal), encoding="utf-8")
        command += ["--proposal", str(tmp_path / "proposal")]
    plain = subprocess.run(command, cwd=ROOT, capture_output=True, check=False)
    explained = subprocess.run([*command, "--explain"], cwd=ROOT, capture_output=True, check=False)
    assert plain.returncode == explained.returncode == int(bool(mismatches)), explained.stderr
    default = json.loads(plain.stdout)
    assert "mismatches" not in default
    assert json.loads(explained.stdout) == {**default, "mismatches": mismatches}


def test_explain_a_same_price_substitution():
    result = subprocess.run([sys.executable, "-m", "mcp_server.replay", "examples/cart-substitution.json",
                             "--proposal", "examples/agent-substitution.json", "--explain"],
                            cwd=ROOT, capture_output=True, check=False)
    assert result.returncode == 1
    assert json.loads(result.stdout)["mismatches"] == ["same_items"]
    assert b"INK" not in result.stdout


def test_explain_reports_a_failed_audit(monkeypatch):
    from mcp_server import replay

    monkeypatch.setattr(replay.store, "verify_audit", lambda: {"ok": False})
    case = json.loads((ROOT / "examples/cart.json").read_text(encoding="utf-8"))
    assert replay.replay(case, explain=True)["mismatches"] == ["audit_ok"]

SCHEMA_PATH = ROOT / "docs" / "cart-v1.schema.json"
FIXTURE_PATHS = (
    ROOT / "examples" / "cart.json",
    ROOT / "examples" / "cart-substitution.json",
    ROOT / "examples" / "cart-cases" / "at-limit.json",
    ROOT / "examples" / "cart-cases" / "over-budget.json",
)


def _cart_validator():
    from jsonschema import Draft202012Validator

    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


@pytest.mark.parametrize("fixture_path", FIXTURE_PATHS, ids=lambda p: str(p.relative_to(ROOT)))
def test_cart_schema_accepts_example_fixtures(fixture_path):
    validator = _cart_validator()
    case = json.loads(fixture_path.read_text(encoding="utf-8"))
    assert list(validator.iter_errors(case)) == []


@pytest.mark.parametrize("qty", [1, 50])
def test_cart_schema_accepts_boundary_quantities(qty):
    validator = _cart_validator()
    case = json.loads((ROOT / "examples" / "cart.json").read_text(encoding="utf-8"))
    case["items"][0]["qty"] = qty
    assert list(validator.iter_errors(case)) == []


def _mutate(case, fn):
    import copy

    updated = copy.deepcopy(case)
    fn(updated)
    return updated


@pytest.mark.parametrize(("name", "mutator"), [
    ("missing_required_field", lambda c: c.pop("expected")),
    ("extra_top_level_key", lambda c: c.update(extra=True)),
    ("extra_item_key", lambda c: c["items"][0].update(price=0)),
    ("boolean_qty_true", lambda c: c["items"][0].update(qty=True)),
    ("boolean_qty_false", lambda c: c["items"][0].update(qty=False)),
    ("qty_zero", lambda c: c["items"][0].update(qty=0)),
    ("qty_fifty_one", lambda c: c["items"][0].update(qty=51)),
    ("allowed_leading_space", lambda c: c.update(allowed=" office")),
    ("allowed_trailing_space", lambda c: c.update(allowed="office ")),
    ("invalid_expected_enum", lambda c: c.update(expected="APPROVED")),
    ("catalog_zero_price", lambda c: c["catalog"][0].update(price_paise=0)),
    ("catalog_negative_stock", lambda c: c["catalog"][0].update(stock=-1)),
])
def test_cart_schema_rejects_malformed_fixtures(name, mutator):
    from mcp_server.replay import InputError, replay

    validator = _cart_validator()
    base = json.loads((ROOT / "examples" / "cart.json").read_text(encoding="utf-8"))
    invalid = _mutate(base, mutator)
    assert list(validator.iter_errors(invalid)), f"schema accepted invalid case: {name}"
    with pytest.raises(InputError):
        replay(invalid)


@pytest.mark.parametrize(("catalog_sku", "item_sku"), [
    ("PAD-21", "pad-21"),
    ("PAD-21", " PAD-21 "),
    ("pad-21", "pad-21"),
    (" PAD-21 ", " PAD-21 "),
])
def test_replay_normalizes_fixture_item_skus(monkeypatch, catalog_sku, item_sku):
    from mcp_server import replay, server

    case = json.loads((ROOT / "examples" / "cart.json").read_text(encoding="utf-8"))
    case["catalog"][0]["sku"] = catalog_sku
    case["items"][0]["sku"] = item_sku
    received = []
    propose = server.tool_propose_purchase

    def record_propose(mid, items):
        received.append(items)
        return propose(mid, items)

    monkeypatch.setattr(server, "tool_propose_purchase", record_propose)
    result = replay.replay(case)
    assert result["matched"] and result["same_items"] and result["audit_ok"]
    assert case["items"][0]["sku"] == item_sku
    assert received == [[{"sku": "PAD-21", "qty": 4}, {"sku": "INK-11", "qty": 1}]]


@pytest.mark.parametrize(("fixture_sku", "proposal_sku"), [
    ("PAD-21", "pad-21"),
    ("PAD-21", " PAD-21 "),
    ("pad-21", " PAD-21 "),
])
def test_replay_normalizes_proposal_item_skus(monkeypatch, fixture_sku, proposal_sku):
    from mcp_server import replay, server

    case = json.loads((ROOT / "examples" / "cart.json").read_text(encoding="utf-8"))
    case["items"][0]["sku"] = fixture_sku
    proposal = [{"sku": proposal_sku, "qty": 4}, {"sku": "INK-11", "qty": 1}]
    received = []
    propose = server.tool_propose_purchase

    def record_propose(mid, items):
        received.append(items)
        return propose(mid, items)

    monkeypatch.setattr(server, "tool_propose_purchase", record_propose)
    result = replay.replay(case, proposal)
    assert result["matched"] and result["same_items"] and result["audit_ok"]
    assert case["items"][0]["sku"] == fixture_sku
    assert proposal[0]["sku"] == proposal_sku
    assert received == [[{"sku": "PAD-21", "qty": 4}, {"sku": "INK-11", "qty": 1}]]


@pytest.mark.parametrize("target", ["items", "proposal"])
def test_replay_rejects_case_variant_duplicate_skus(target):
    from mcp_server.replay import InputError, replay

    case = json.loads((ROOT / "examples" / "cart.json").read_text(encoding="utf-8"))
    basket = [{"sku": "pad-21", "qty": 1}, {"sku": "PAD-21", "qty": 1}]
    proposal = None
    if target == "items":
        case["items"] = basket
    else:
        proposal = basket
    with pytest.raises(InputError, match=rf"{target}, row 2: sku must be unique") as exc_info:
        replay(case, proposal)
    assert "pad-21" not in str(exc_info.value) and "PAD-21" not in str(exc_info.value)


@pytest.mark.parametrize("bad_sku", ["UNKNOWN", "   ", 123, None, ["PAD-21"]])
def test_replay_rejects_invalid_item_skus(bad_sku):
    from mcp_server.replay import InputError, replay

    case = json.loads((ROOT / "examples" / "cart.json").read_text(encoding="utf-8"))
    case["items"][0]["sku"] = bad_sku
    with pytest.raises(InputError, match=r"items, row 1: sku"):
        replay(case)


@pytest.mark.parametrize("bad_qty", [0, 51, True])
def test_replay_rejects_invalid_item_quantities_with_normalized_sku(bad_qty):
    from mcp_server.replay import InputError, replay

    case = json.loads((ROOT / "examples" / "cart.json").read_text(encoding="utf-8"))
    case["items"][0] = {"sku": " pad-21 ", "qty": bad_qty}
    with pytest.raises(InputError, match=r"items, row 1: qty"):
        replay(case)

