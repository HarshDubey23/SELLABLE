"""An unusable demo mission is a clear 4xx, not a 500 (#672)."""
import json
import time

import pytest
from fastapi.testclient import TestClient

from apps.api.agent import runner, scenarios
from apps.api.main import app

ROUTES = ["/agent/run-mission", "/agent/run-scenario/happy_path"]
AUTH = {"X-API-Key": "test_app_api_key"}
FIX = "python scripts/sign_mission.py happy_path"


@pytest.fixture
def missions_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(scenarios, "MISSIONS_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def ran(monkeypatch):
    """Record what reaches the buyer agent, without running it."""
    calls = []

    async def fake_run_mission(mission, **_kwargs):
        calls.append(mission)
        return {"status": "ran"}

    monkeypatch.setattr(runner, "run_mission", fake_run_mission)
    return calls


def _save(directory, expires_at):
    mission = {"mission_id": "MSN-TEST", "intent": "cricket gift",
               "budget_paise": 200000, "allowed_categories": ["cricket"],
               "expires_at": expires_at, "signature": "0" * 64}
    (directory / "happy_path.json").write_text(json.dumps(mission),
                                               encoding="utf-8")
    return mission


def _happy_path_listing(client):
    listed = client.get("/agent/scenarios").json()["scenarios"]
    return next(s for s in listed if s["id"] == "happy_path")


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("expires_at, status, code", [
    (None, 404, "MISSION_NOT_SIGNED"),
    (1, 410, "MISSION_EXPIRED"),
])
def test_unusable_mission_is_refused_with_the_fix(
        missions_dir, ran, route, expires_at, status, code):
    if expires_at is not None:
        _save(missions_dir, expires_at)
    client = TestClient(app)

    response = client.post(route, headers=AUTH)

    assert response.status_code == status
    error = response.json()["detail"]["error"]
    assert error["error_code"] == code
    assert FIX in error["message"]
    assert str(missions_dir) not in error["message"]
    assert ran == []
    listing = _happy_path_listing(client)
    assert listing["ready"] is False
    assert listing["fix"] == FIX


@pytest.mark.parametrize("route", ROUTES)
def test_valid_mission_runs(missions_dir, ran, route):
    mission = _save(missions_dir, int(time.time()) + 3600)
    client = TestClient(app)

    response = client.post(route, headers=AUTH)

    assert response.status_code == 200
    assert response.json()["status"] == "ran"
    assert ran == [mission]
    listing = _happy_path_listing(client)
    assert listing["ready"] is True
    assert "fix" not in listing
