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

