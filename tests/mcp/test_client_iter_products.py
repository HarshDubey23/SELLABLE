"""Lazy catalog iteration over fake search pages, for both Python clients.

No merchant is started: ``search_page`` is replaced with a recording fake, so
the tests can count exactly how many page requests iteration makes.
"""
import asyncio

import pytest

from mcp_server.client import AsyncClient, Client

FILTERS = {"category": "stationery", "max_price_inr": 500, "max_results": 2}


def _page(skus, next_cursor=None):
    page = {"count": len(skus), "results": [{"sku": sku} for sku in skus]}
    if next_cursor is not None:
        page["next_cursor"] = next_cursor
    return page


# Three pages, the last one without a cursor.
PAGES = {
    None: _page(["A", "B"], "cursor-1"),
    "cursor-1": _page(["C"], "cursor-2"),
    "cursor-2": _page(["D", "E"]),
}


def _fake_client(client_cls, pages):
    """A client whose search_page serves `pages` keyed by cursor and records calls."""
    client = client_cls.__new__(client_cls)
    calls = []

    def record(query, cursor, category, max_price_inr, max_results):
        calls.append({"query": query, "cursor": cursor, "category": category,
                      "max_price_inr": max_price_inr, "max_results": max_results})
        return pages[cursor]

    if client_cls is AsyncClient:
        async def search_page(query="", cursor=None, *, category=None,
                              max_price_inr=None, max_results=None):
            return record(query, cursor, category, max_price_inr, max_results)
    else:
        def search_page(query="", cursor=None, *, category=None,
                        max_price_inr=None, max_results=None):
            return record(query, cursor, category, max_price_inr, max_results)

    client.search_page = search_page
    return client, calls


def _expected_calls(cursors):
    return [{"query": "notebook", "cursor": cursor, **FILTERS} for cursor in cursors]


def test_sync_iter_products_walks_every_page_in_order_with_the_same_filters():
    client, calls = _fake_client(Client, PAGES)
    products = list(client.iter_products("notebook", **FILTERS))
    assert [p["sku"] for p in products] == ["A", "B", "C", "D", "E"]
    # One request per page, identical filters each time, and no request
    # after the last page (which carries no next_cursor).
    assert calls == _expected_calls([None, "cursor-1", "cursor-2"])


def test_async_iter_products_walks_every_page_in_order_with_the_same_filters():
    client, calls = _fake_client(AsyncClient, PAGES)

    async def run():
        return [p async for p in client.iter_products("notebook", **FILTERS)]

    products = asyncio.run(run())
    assert [p["sku"] for p in products] == ["A", "B", "C", "D", "E"]
    assert calls == _expected_calls([None, "cursor-1", "cursor-2"])


def test_sync_early_break_makes_no_extra_request():
    client, calls = _fake_client(Client, PAGES)
    products = client.iter_products("notebook", **FILTERS)
    assert calls == []  # nothing is fetched before the consumer advances
    for product in products:
        assert product["sku"] == "A"
        break
    assert calls == _expected_calls([None])


def test_async_early_break_makes_no_extra_request():
    client, calls = _fake_client(AsyncClient, PAGES)

    async def run():
        products = client.iter_products("notebook", **FILTERS)
        assert calls == []  # nothing is fetched before the consumer advances
        async for product in products:
            assert product["sku"] == "A"
            break
        await products.aclose()

    asyncio.run(run())
    assert calls == _expected_calls([None])


def test_sync_page_is_fetched_only_when_the_consumer_advances_past_it():
    client, calls = _fake_client(Client, PAGES)
    products = client.iter_products("notebook", **FILTERS)
    assert next(products)["sku"] == "A"
    assert next(products)["sku"] == "B"  # first page exhausted...
    assert calls == _expected_calls([None])  # ...but page two is not fetched yet
    assert next(products)["sku"] == "C"
    assert calls == _expected_calls([None, "cursor-1"])


def test_async_page_is_fetched_only_when_the_consumer_advances_past_it():
    client, calls = _fake_client(AsyncClient, PAGES)

    async def run():
        products = client.iter_products("notebook", **FILTERS)
        assert (await anext(products))["sku"] == "A"
        assert (await anext(products))["sku"] == "B"  # first page exhausted...
        assert calls == _expected_calls([None])  # ...but page two is not fetched yet
        assert (await anext(products))["sku"] == "C"
        assert calls == _expected_calls([None, "cursor-1"])
        await products.aclose()

    asyncio.run(run())


@pytest.mark.parametrize("client_cls", [Client, AsyncClient])
def test_iter_products_with_no_matches_makes_one_request(client_cls):
    client, calls = _fake_client(client_cls, {None: _page([])})
    if client_cls is AsyncClient:
        async def run():
            return [p async for p in client.iter_products("notebook", **FILTERS)]

        products = asyncio.run(run())
    else:
        products = list(client.iter_products("notebook", **FILTERS))
    assert products == []
    assert calls == _expected_calls([None])


@pytest.mark.parametrize("client_cls", [Client, AsyncClient])
def test_iter_products_fails_clearly_on_a_repeated_cursor(client_cls):
    pages = {None: _page(["A"], "cursor-1"), "cursor-1": _page(["B"], "cursor-1")}
    client, calls = _fake_client(client_cls, pages)
    seen = []

    if client_cls is AsyncClient:
        async def run():
            async for product in client.iter_products("notebook", **FILTERS):
                seen.append(product["sku"])

        with pytest.raises(RuntimeError, match="repeated search cursor"):
            asyncio.run(run())
    else:
        with pytest.raises(RuntimeError, match="repeated search cursor"):
            for product in client.iter_products("notebook", **FILTERS):
                seen.append(product["sku"])

    assert seen == ["A", "B"]  # products before the repeat are still yielded
    assert calls == _expected_calls([None, "cursor-1"])  # no third, looping request


def test_sync_iter_products_fails_on_a_cursor_cycle():
    pages = {
        None: _page(["A"], "cursor-1"),
        "cursor-1": _page(["B"], "cursor-2"),
        "cursor-2": _page(["C"], "cursor-1"),
    }
    client, calls = _fake_client(Client, pages)
    with pytest.raises(RuntimeError, match="repeated search cursor"):
        list(client.iter_products("notebook", **FILTERS))
    assert calls == _expected_calls([None, "cursor-1", "cursor-2"])
