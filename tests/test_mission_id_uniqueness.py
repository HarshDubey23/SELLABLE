import asyncio
import time
from types import SimpleNamespace

from fastapi.testclient import TestClient

from apps.api import demo, execution, revocation
from apps.api.agent import runner
from apps.api.gateway.types import Decision
from apps.api.growth import api as growth_api
from apps.api.growth import loop as growth_loop
from apps.api.main import app
from apps.api.store import db as store

client = TestClient(app)


def _freeze_time(monkeypatch, ts: int = 1798000000) -> None:
    monkeypatch.setattr(time, "time", lambda: float(ts))


def test_ui_runner_mints_distinct_mission_ids_and_isolates_spend_and_revocation(monkeypatch):
    _freeze_time(monkeypatch)
    seen_missions: list[dict] = []

    async def fake_run_mission(mission_dict: dict) -> dict:
        seen_missions.append(mission_dict)
        return {"trace": {"events": []}, "order_id": None, "amount_paise": 0}

    monkeypatch.setattr(runner, "run_mission", fake_run_mission)
    headers = {"X-API-Key": "test_app_api_key"}

    r1 = client.post(
        "/agent/run_full_mission",
        json={"intent": "Buy cricket bat", "budget_inr": 2000},
        headers=headers,
    )
    r2 = client.post(
        "/agent/run_full_mission",
        json={"intent": "Buy cricket bat", "budget_inr": 2000},
        headers=headers,
    )
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert len(seen_missions) == 2

    m1 = seen_missions[0]["mission_id"]
    m2 = seen_missions[1]["mission_id"]
    assert m1.startswith("MSN-UI-1798000000-")
    assert m2.startswith("MSN-UI-1798000000-")
    assert m1 != m2

    # Committed spend and revocation on mission 1 never bleed into mission 2.
    execution.open_execution(
        mission_id=m1,
        proposal_hash="h1",
        approve_seq=1,
        quote_id="q1",
        amount_paise=50000,
        currency="INR",
        idempotency_key="idem-1",
        provider="razorpay",
        now_ts=1798000000,
    )
    assert execution.committed_spend(m1) == 50000
    assert execution.committed_spend(m2) == 0

    revocation.revoke(m1, "user aborted", now_ts=1798000000)
    assert revocation.is_revoked(m1) is True
    assert revocation.is_revoked(m2) is False


def test_growth_transact_loop_demo_and_negotiation_mint_distinct_ids_in_same_second(monkeypatch):
    _freeze_time(monkeypatch)
    monkeypatch.setenv("SELLABLE_RATE_LIMIT", "0")

    # 1. POST /growth/transact
    captured_growth_ids: list[str] = []

    async def fake_submit(req):
        mid = req.mission["mission_id"]
        captured_growth_ids.append(mid)
        execution.open_execution(
            mission_id=mid,
            proposal_hash=f"prop-{len(captured_growth_ids)}",
            approve_seq=len(captured_growth_ids),
            quote_id=f"qt-{len(captured_growth_ids)}",
            amount_paise=12000,
            currency="INR",
            idempotency_key=f"idk-{mid}",
            provider="razorpay",
            now_ts=1798000000,
        )
        return {"data": {"decision": "REJECT"}}

    monkeypatch.setattr(growth_api, "tool_submit_proposal", fake_submit)

    g1 = client.post("/growth/transact", json={"items": [{"sku": "BAT-001", "qty": 1}]})
    g2 = client.post("/growth/transact", json={"items": [{"sku": "BAT-001", "qty": 1}]})
    assert g1.status_code == 200 and g2.status_code == 200
    assert len(captured_growth_ids) == 2
    assert captured_growth_ids[0].startswith("GRW-1798000000-")
    assert captured_growth_ids[1].startswith("GRW-1798000000-")
    assert captured_growth_ids[0] != captured_growth_ids[1]
    assert execution.committed_spend(captured_growth_ids[0]) == 12000
    assert execution.committed_spend(captured_growth_ids[1]) == 12000

    # 2. growth.loop.execute_and_measure_growth_loop
    loop_ids: list[str] = []

    async def fake_loop_submit(req):
        loop_ids.append(req.mission["mission_id"])
        return {"data": {"decision": "REJECT", "reason": "test"}}

    monkeypatch.setattr(growth_loop, "tool_submit_proposal", fake_loop_submit)
    store.save_growth_action({
        "action_id": "act-uniq-1",
        "title": "Test bundle",
        "base_sku": "BAT-001",
        "bundle_skus": "BAT-001",
        "proposed_price_paise": 249900,
        "baseline_aov_paise": 149900,
        "status": "APPROVED",
    })
    store.save_growth_action({
        "action_id": "act-uniq-2",
        "title": "Test bundle",
        "base_sku": "BAT-001",
        "bundle_skus": "BAT-001",
        "proposed_price_paise": 249900,
        "baseline_aov_paise": 149900,
        "status": "APPROVED",
    })

    asyncio.run(growth_loop.execute_and_measure_growth_loop("act-uniq-1"))
    asyncio.run(growth_loop.execute_and_measure_growth_loop("act-uniq-2"))
    assert len(loop_ids) == 2
    assert loop_ids[0].startswith("LOOP-1798000000-")
    assert loop_ids[1].startswith("LOOP-1798000000-")
    assert loop_ids[0] != loop_ids[1]

    # 3. GET /demo/injection/1
    demo_ids: list[str] = []
    orig_build = demo._build_signed_mission

    def spy_build(mission_id: str, *args, **kwargs):
        demo_ids.append(mission_id)
        return orig_build(mission_id, *args, **kwargs)

    monkeypatch.setattr(demo, "_build_signed_mission", spy_build)
    d1 = client.get("/demo/injection/1")
    d2 = client.get("/demo/injection/1")
    assert d1.status_code == 200 and d2.status_code == 200
    assert len(demo_ids) == 2
    assert demo_ids[0].startswith("MSN-DEMO-I1-1798000000-")
    assert demo_ids[1].startswith("MSN-DEMO-I1-1798000000-")
    assert demo_ids[0] != demo_ids[1]

    # 4. POST /demo/e2e
    monkeypatch.setattr(demo, "rp_client_has_credentials", lambda: True)
    monkeypatch.setattr(
        demo,
        "evaluate",
        lambda **kwargs: SimpleNamespace(
            decision=Decision.REJECT, rule_id="TEST", reason="test", proposal_hash="h"
        ),
    )
    e1 = client.post("/demo/e2e", headers={"X-API-Key": "test_app_api_key"})
    e2 = client.post("/demo/e2e", headers={"X-API-Key": "test_app_api_key"})
    assert e1.status_code == 200 and e2.status_code == 200
    em1 = e1.json()["steps"][0]["mission_id"]
    em2 = e2.json()["steps"][0]["mission_id"]
    assert em1.startswith("MSN-E2E-1798000000-")
    assert em2.startswith("MSN-E2E-1798000000-")
    assert em1 != em2

    # 5. POST /negotiation/demo
    n1 = client.post("/negotiation/demo", json={"sku": "BAT-001"})
    n2 = client.post("/negotiation/demo", json={"sku": "BAT-001"})
    assert n1.status_code == 200 and n2.status_code == 200
    nm1 = n1.json()["mission_id"]
    nm2 = n2.json()["mission_id"]
    assert nm1.startswith("MSN-DEMO-NEG-1798000000-")
    assert nm2.startswith("MSN-DEMO-NEG-1798000000-")
    assert nm1 != nm2
