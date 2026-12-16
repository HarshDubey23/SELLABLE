"""/agent/run_full_mission signs a mission for an unauthenticated caller,
so its body is the user's limits as far as the gateway is concerned.
Anything malformed or out of range must be refused before signing (#48)."""
import pytest
from fastapi.testclient import TestClient

from apps.api.agent import runner


@pytest.fixture
def client():
    from apps.api.main import app
    return TestClient(app, raise_server_exceptions=False)


@pytest.mark.parametrize("body", [
    {"budget_inr": "abc"},
    {"budget_inr": "nan"},
    {"budget_inr": "inf"},
    {"budget_inr": 0},
    {"budget_inr": -500},
    {"budget_inr": 1e15},
    {"upsell_cap": "x"},
    {"upsell_cap": 1000},
    {"upsell_cap": 0.5},
    {"allowed_categories": 5},
    {"allowed_categories": []},
    {"allowed_categories": ["weapons"]},
])
def test_bad_mission_request_is_refused_before_signing(client, monkeypatch, body):
    signed = []
    monkeypatch.setattr("apps.api.issuer.issue_mission",
                        lambda **kw: signed.append(kw) or {})
    resp = client.post("/agent/run_full_mission", json=body)
    assert resp.status_code == 422
    assert resp.json()["detail"]["error"]["error_code"] == "INVALID_MISSION_REQUEST"
    assert signed == []


def test_valid_mission_request_is_signed_with_its_limits(client, monkeypatch):
    signed = []

    def fake_issue(**kw):
        signed.append(kw)
        return {"mission_id": kw["mission_id"]}

    async def fake_run(mission):
        return {"status": "ok"}

    monkeypatch.setattr("apps.api.issuer.issue_mission", fake_issue)
    monkeypatch.setattr(runner, "run_mission", fake_run)
    resp = client.post("/agent/run_full_mission", json={
        "budget_inr": 5000, "upsell_cap": 1.3, "allowed_categories": "books"})
    assert resp.status_code == 200
    assert signed[0]["budget_paise"] == 500000
    assert signed[0]["upsell_cap"] == 1.3
    assert signed[0]["allowed_categories"] == ("books",)


def test_budget_with_paise_is_signed_exactly(client, monkeypatch):
    signed = []
    monkeypatch.setattr("apps.api.issuer.issue_mission",
                        lambda **kw: signed.append(kw) or {"mission_id": kw["mission_id"]})

    async def fake_run(mission):
        return {"status": "ok"}

    monkeypatch.setattr(runner, "run_mission", fake_run)
    assert client.post("/agent/run_full_mission",
                       json={"budget_inr": 64.35}).status_code == 200
    assert signed[0]["budget_paise"] == 6435
