"""
tests/test_api_surface.py - Key API endpoint smoke tests.
"""
import os
import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client():
    from apps.api.main import app
    with TestClient(app) as client:
        yield client


def test_health(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "alive"
    assert "audit_chain_ok" in data


def test_audit_verify(client):
    resp = client.get("/audit/verify")
    assert resp.status_code == 200
    data = resp.json()
    assert data["verified"] is True
    assert data["reason"] == "ok"
    assert data["genesis_action"] == "GENESIS"


def test_audit_endpoint(client):
    resp = client.get("/audit")
    assert resp.status_code == 200
    data = resp.json()
    assert "entries" in data
    assert data["verified"] is True


def test_policy_endpoint(client):
    resp = client.get("/policy")
    assert resp.status_code == 200
    data = resp.json()
    assert "rules" in data
    assert len(data["rules"]) > 0


def test_security_score_expects_every_registered_rule(client):
    checks = client.get("/api/v1/security-score").json()["checks"]
    assert checks["policy_rules_registered"]["ok"] is True


def test_rules_endpoint(client):
    resp = client.get("/rules")
    assert resp.status_code == 200
    data = resp.json()
    assert data["count"] >= 12


def test_catalog_endpoint(client):
    resp = client.get("/catalog")
    assert resp.status_code == 200
    data = resp.json()
    assert data["count"] > 0


def test_invariant_money_calls(client):
    resp = client.get("/invariant/money-calls")
    assert resp.status_code == 200
    data = resp.json()
    assert "money_calls" in data
    assert "boundary_calls" in data["money_calls"]


def test_attack_scenarios_list(client):
    resp = client.get("/attack/scenarios")
    assert resp.status_code == 200
    data = resp.json()
    assert data["count"] == len(data["scenarios"]) == 11
    assert any(s["id"] == "A11_MERCHANT_MISMATCH" for s in data["scenarios"])


def test_gateway_proof(client):
    resp = client.get("/gateway/proof")
    assert resp.status_code == 200
    data = resp.json()
    assert "source_sha256" in data


def test_manifest(client):
    resp = client.get("/.well-known/agent-manifest.json")
    assert resp.status_code == 200
    data = resp.json()
    assert "tools" in data


def test_search_products(client):
    resp = client.get("/tools/search_products?query=bat")
    assert resp.status_code == 200
    data = resp.json()
    assert "results" in data


def test_get_product(client):
    resp = client.get("/tools/get_product/BAT-001")
    assert resp.status_code == 200
    data = resp.json()
    # Response may be flat {sku, name, ...} or nested {"product": {...}}
    product = data.get("product", data)
    assert product.get("sku") == "BAT-001"
    assert "price_paise" in product


def test_validation_errors_handle_infinity_and_surrogates(client):
    cases = [
        ("/discovery/search", '{"query": "x", "budget_paise": Infinity}', "budget_paise"),
        ("/discovery/search", '{"query": "x", "budget_paise": "\\ud800"}', "budget_paise"),
        ("/demo/kill-switch", '{"confirm": Infinity}', "confirm"),
        ("/demo/kill-switch", '{"confirm": "\\ud800"}', "confirm"),
        ("/growth/evaluate", '{"intent": "x", "budget_paise": Infinity}', "budget_paise"),
        ("/growth/evaluate", '{"intent": "x", "budget_paise": "\\ud800"}', "budget_paise"),
    ]
    for path, raw_body, expected_field in cases:
        resp = client.post(
            path,
            content=raw_body,
            headers={"Content-Type": "application/json"},
        )
        assert resp.status_code == 422, f"{path} returned {resp.status_code}: {resp.text}"
        detail = resp.json()["detail"]
        assert isinstance(detail, list) and detail
        assert any(expected_field in err.get("loc", []) for err in detail)
        assert all("input" not in err for err in detail)

    # Normal 422 still names the offending field.
    normal = client.post("/discovery/search", json={"query": "x", "budget_paise": "not-a-number"})
    assert normal.status_code == 422
    assert any("budget_paise" in err.get("loc", []) for err in normal.json()["detail"])


def _seed_audit_chain(count: int = 5) -> None:
    from apps.api.audit import chain as audit_chain

    for index in range(count):
        audit_chain.append(actor="pager", action=f"PAGE_{index}", payload={"index": index})


def test_audit_without_parameters_returns_the_whole_log(client):
    from apps.api.audit import chain as audit_chain

    _seed_audit_chain(5)

    resp = client.get("/audit")

    assert resp.status_code == 200
    data = resp.json()
    assert list(data) == ["entries", "verified", "reason", "entry_count"]
    assert data["reason"] == "ok"
    assert data["entries"] == audit_chain.entries()
    assert data["entry_count"] == 6
    assert data["verified"] is True


def test_audit_first_page(client):
    _seed_audit_chain()

    resp = client.get("/audit", params={"limit": 3})

    assert resp.status_code == 200
    data = resp.json()
    assert [entry["seq"] for entry in data["entries"]] == [0, 1, 2]
    assert data["entry_count"] == 6
    assert data["verified"] is True


def test_audit_middle_page(client):
    _seed_audit_chain()

    resp = client.get("/audit", params={"after": 2, "limit": 2})

    assert resp.status_code == 200
    assert [entry["seq"] for entry in resp.json()["entries"]] == [3, 4]


def test_audit_last_page_and_after_the_end(client):
    _seed_audit_chain()

    last = client.get("/audit", params={"after": 4})
    assert [entry["seq"] for entry in last.json()["entries"]] == [5]

    past_end = client.get("/audit", params={"after": 99})
    assert past_end.status_code == 200
    assert past_end.json()["entries"] == []
    assert past_end.json()["entry_count"] == 6
    assert past_end.json()["verified"] is True


def test_audit_omitted_after_starts_at_genesis_and_after_zero_does_not(client):
    _seed_audit_chain(3)

    whole = client.get("/audit").json()
    assert [entry["seq"] for entry in whole["entries"]] == [0, 1, 2, 3]

    from_zero = client.get("/audit", params={"after": 0}).json()
    assert [entry["seq"] for entry in from_zero["entries"]] == [1, 2, 3]


def test_audit_rejects_out_of_range_paging(client):
    _seed_audit_chain(1)

    for params in ({"limit": 0}, {"limit": 1001}, {"after": -1}):
        resp = client.get("/audit", params=params)
        assert resp.status_code == 422, params

    assert client.get("/audit", params={"limit": 1000}).status_code == 200


def test_audit_cursor_walk_reaches_every_entry_once(client):
    _seed_audit_chain(5)

    seen: list[int] = []
    cursor = None
    for _ in range(10):
        params = {"limit": 2}
        if cursor is not None:
            params["after"] = cursor
        data = client.get("/audit", params=params).json()
        assert data["entry_count"] == 6
        assert data["verified"] is True
        if not data["entries"]:
            break
        assert len(data["entries"]) <= 2, "a page longer than limit means limit was ignored"
        seen.extend(entry["seq"] for entry in data["entries"])
        cursor = data["entries"][-1]["seq"]

    assert seen == [0, 1, 2, 3, 4, 5]


def test_audit_limit_boundaries(client):
    from apps.api.audit import chain as audit_chain

    # More entries than the cap, so a cap of 999 and a cap of 1000 cannot both
    # pass this test, and the comparison is by entry, so returning the last
    # thousand or repeating one entry cannot pass it either.
    _seed_audit_chain(1005)

    smallest = client.get("/audit", params={"limit": 1}).json()
    assert [entry["seq"] for entry in smallest["entries"]] == [0]

    largest = client.get("/audit", params={"limit": 1000})
    assert largest.status_code == 200
    assert largest.json()["entries"] == audit_chain.entries()[:1000]
    assert largest.json()["entry_count"] == 1006

    whole = client.get("/audit").json()
    assert whole["entries"] == audit_chain.entries()


def test_audit_invalid_values_use_fastapi_validation(client):
    # The maintainer asked for FastAPI's own validation rather than a hand-built
    # error body, so every invalid value is the framework's list-shaped 422 and
    # none of them is a 500 or a silently clamped page.
    _seed_audit_chain(1)

    for params in (
        {"limit": 0},
        {"limit": 1001},
        {"after": -1},
        {"limit": "abc"},
        {"after": "abc"},
    ):
        resp = client.get("/audit", params=params)
        assert resp.status_code == 422, params
        assert isinstance(resp.json()["detail"], list), params


def test_audit_page_still_verifies_the_whole_chain(client):
    from apps.api.audit import chain as audit_chain

    _seed_audit_chain(4)
    # The endpoint verifies the live chain, so tamper the live entry rather
    # than the database row: the point of the test is that the page is small
    # and the verification is not.
    tampered = audit_chain._chain[4]
    original = tampered["payload_hash"]

    try:
        tampered["payload_hash"] = "forged"
        data = client.get("/audit", params={"limit": 1}).json()
        # Verification of the whole chain already held before this change; the
        # assertion below is a regression guard for that behaviour, and it is
        # deliberately first so the paging assertion cannot hide behind it.
        assert data["verified"] is False
        assert [entry["seq"] for entry in data["entries"]] == [0]

        empty_page = client.get("/audit", params={"after": 99}).json()
        assert empty_page["verified"] is False
        assert empty_page["entries"] == []
    finally:
        tampered["payload_hash"] = original


@pytest.mark.parametrize("path, maximum", [
    ("/tools/search_products", 100),
    ("/executions", 1000),
])
@pytest.mark.parametrize("limit", [-1, 0, "over", 99999999999999999999999, "abc", "1.5"])
def test_list_limits_reject_invalid_requests(client, monkeypatch, path, maximum, limit):
    from apps.api import execution_api, tools

    def unexpected_read(*args, **kwargs):
        pytest.fail("invalid limit must be rejected before reading results")

    monkeypatch.setattr(tools, "catalog_search", unexpected_read)
    monkeypatch.setattr(execution_api.ex, "list_executions", unexpected_read)
    resp = client.get(path, params={"limit": maximum + 1 if limit == "over" else limit})
    assert resp.status_code == 422
    assert any(error["loc"] == ["query", "limit"] for error in resp.json()["detail"])


@pytest.mark.parametrize("limit, expected", [(None, 10), (1, 1), (3, 3), (100, 100)])
def test_product_search_limit_and_default(client, limit, expected):
    from apps.api.tools import catalog_search

    available = len(catalog_search(""))
    resp = client.get("/tools/search_products", params={} if limit is None else {"limit": limit})
    assert resp.status_code == 200
    data = resp.json()
    assert data["count"] == len(data["results"]) == min(expected, available)


@pytest.mark.parametrize("limit, expected", [(None, 50), (1, 1), (3, 3), (1000, 1000)])
def test_execution_list_limit_and_default(client, monkeypatch, limit, expected):
    from apps.api import execution_api

    original = execution_api.ex.list_executions
    seen = []

    def record_limit(*, state, limit):
        seen.append(limit)
        return original(state=state, limit=limit)

    monkeypatch.setattr(execution_api.ex, "list_executions", record_limit)
    resp = client.get("/executions", params={} if limit is None else {"limit": limit})
    assert resp.status_code == 200
    assert seen == [expected]
    assert len(resp.json()["executions"]) <= expected


@pytest.mark.parametrize(
    "bad_item",
    [
        {"sku": "XKIDS-001", "qty": 1.5},
        {"sku": "XKIDS-001", "qty": True},
        {"sku": "XKIDS-001", "qty": "two"},
        "XKIDS-001",
    ],
)
def test_quote_and_submit_proposal_reject_non_integer_qty_or_non_object_line(client, bad_item):
    hdr = {"X-API-Key": os.environ["APP_API_KEY"]}
    quote_resp = client.post("/tools/quote", json={"mission_id": "m", "items": [bad_item]}, headers=hdr)
    assert 400 <= quote_resp.status_code < 500
    assert "item 0" in str(quote_resp.json()["detail"])

    submit_resp = client.post(
        "/tools/submit_proposal",
        json={"mission": {"mission_id": "m", "budget_paise": 500000}, "items": [bad_item]},
        headers=hdr,
    )
    assert 400 <= submit_resp.status_code < 500
    assert "item 0" in str(submit_resp.json()["detail"])


def test_quote_accepts_normal_whole_number_basket(client):
    hdr = {"X-API-Key": os.environ["APP_API_KEY"]}
    resp = client.post(
        "/tools/quote",
        json={"mission_id": "m", "items": [{"sku": "XKIDS-001", "qty": 2}]},
        headers=hdr,
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["items"][0]["qty"] == 2
