"""Regression tests: a decimal rupee ceiling keeps the paise it names (issue #571).

``tool_search_catalog`` compared integer paise against ``max_price_inr * 100``.
In Python ``0.29 * 100`` is 28.999999999999996, so a 29-paise product fell
outside a 0.29 ceiling even though the ceiling names exactly that price.
"""

import pytest

from mcp_server import server


def _product(name, price_paise):
    return {
        "name": name,
        "category": "tiny",
        "price_paise": price_paise,
        "description": name,
        "rating": 4.0,
        "attributes": {},
        "stock": 5,
    }


@pytest.fixture
def tiny_catalog():
    catalog = {
        "T28": _product("Twenty eight paise", 28),
        "T29": _product("Twenty nine paise", 29),
        "T30": _product("Thirty paise", 30),
    }
    token = server.catalog_override.set(catalog)
    try:
        yield catalog
    finally:
        server.catalog_override.reset(token)


def _skus(result):
    return sorted(item["sku"] for item in result["results"])


def test_decimal_ceiling_keeps_an_item_priced_exactly_at_the_limit(tiny_catalog):
    assert _skus(server.tool_search_catalog(max_price_inr=0.29)) == ["T28", "T29"]


def test_ceiling_just_below_a_price_still_excludes_it(tiny_catalog):
    assert _skus(server.tool_search_catalog(max_price_inr=0.28)) == ["T28"]


def test_ceiling_above_every_price_returns_everything(tiny_catalog):
    assert _skus(server.tool_search_catalog(max_price_inr=0.30)) == ["T28", "T29", "T30"]


def test_whole_rupee_ceiling_keeps_an_item_priced_exactly_at_the_limit():
    catalog = {
        "W99": _product("Ninety nine paise", 99),
        "W100": _product("One rupee", 100),
        "W101": _product("One rupee one paise", 101),
    }
    token = server.catalog_override.set(catalog)
    try:
        assert _skus(server.tool_search_catalog(max_price_inr=1.0)) == ["W100", "W99"]
        assert _skus(server.tool_search_catalog(max_price_inr=1.01)) == ["W100", "W101", "W99"]
    finally:
        server.catalog_override.reset(token)


def test_ceiling_with_more_decimals_than_paise_truncates_the_fraction(tiny_catalog):
    # 0.294 rupees is 29.4 paise: the 29-paise item is inside it, the 30-paise one is not.
    assert _skus(server.tool_search_catalog(max_price_inr=0.294)) == ["T28", "T29"]


def test_mission_new_warns_on_ineffective_price_or_budget_limits(tmp_path) -> None:
    from tests.mcp.test_mcp_server import cli

    home = tmp_path / "home"
    home.mkdir()

    r1 = cli(home, "mission", "new", "--budget", "2000", "--category", "books", "--max-item-price", "3000")
    assert r1.returncode == 0
    assert "Warning:" in r1.stderr and "max-item-price" in r1.stderr

    r2 = cli(home, "mission", "new", "--budget", "2000", "--category", "books", "--max-item-price", "1")
    assert r2.returncode == 0
    assert "Warning:" in r2.stderr and "nothing can be bought" in r2.stderr

    r3 = cli(home, "mission", "new", "--budget", "5", "--category", "books")
    assert r3.returncode == 0
    assert "Warning:" in r3.stderr and "nothing can be bought" in r3.stderr

    r4 = cli(home, "mission", "new", "--budget", "100", "--category", "books", "--currency", "USD")
    assert r4.returncode == 0
    assert "cheapest matching item" not in r4.stderr
