"""Automated Pytest Suite for Chaos Monkey Fault-Injection & Invariants.

Arming a fault is gated behind CHAOS_ENABLED, because it changes how every
other route on the server behaves and the arming endpoints are
unauthenticated. A drill sets the flag deliberately; the gate itself is
asserted in `test_arming_is_refused_when_chaos_is_not_enabled`, which
runs with the flag off.
"""
import asyncio
import os
import socket

import pytest
from fastapi.testclient import TestClient

from apps.api.chaos.engine import chaos_engine
from apps.api.chaos.scenarios import scenario_runner
from apps.api.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def _chaos_enabled(monkeypatch):
    """Every drill in this file is a deliberate drill."""
    monkeypatch.setenv("CHAOS_ENABLED", "true")


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """Drills run offline: refuse, and then report, any connection that leaves this machine.

    The attempts are recorded as well as refused, because the drills catch exceptions.
    """
    real_connect = socket.socket.connect
    attempts = []

    def connect(sock, address):
        host = address[0] if isinstance(address, tuple) else address
        if isinstance(host, str) and host not in ("127.0.0.1", "::1", "localhost"):
            attempts.append(address)
            raise OSError(f"chaos drill tried to connect to {address}")
        return real_connect(sock, address)

    real_getaddrinfo = socket.getaddrinfo

    def getaddrinfo(host, *args, **kwargs):
        if isinstance(host, str) and host not in ("127.0.0.1", "::1", "localhost"):
            attempts.append(host)
            raise OSError(f"chaos drill tried to look up {host}")
        return real_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    yield
    assert not attempts, f"chaos drill opened network connections: {attempts}"


def test_arming_is_refused_when_chaos_is_not_enabled(monkeypatch):
    """The gate, asserted rather than assumed.

    Without it, anyone who can reach a public deploy can arm a latency
    spike or a 5xx flake on the checkout route. Reads stay open — watching
    a drill is harmless, running one is not.
    """
    monkeypatch.delenv("CHAOS_ENABLED", raising=False)

    armed = client.post("/api/chaos/faults", json={
        "fault_id": "f-should-not-arm", "type": "flake_5xx",
        "target_route": "/discovery/checkout", "duration_ms": 5000})
    assert armed.status_code == 403
    assert armed.json()["detail"]["error"]["error_code"] == "CHAOS_DISABLED"

    assert client.post("/api/chaos/reset").status_code == 403
    assert client.post(
        "/api/chaos/scenarios/duplicate_storm/run").status_code == 403

    # Reading is always allowed.
    assert client.get("/api/chaos/status").status_code == 200


def test_chaos_safety_check():
    """Safety check: refuse to arm if key is live mode."""
    safe, msg = chaos_engine.check_safety()
    assert safe is True
    assert "rzp_test_" in os.environ.get("RAZORPAY_KEY_ID", "rzp_test_")


def test_arm_and_disarm_fault():
    """Test arming and disarming a fault via API."""
    res = client.post("/api/chaos/faults", json={
        "fault_id": "f-test-lat",
        "type": "latency_spike",
        "target_route": "/tools/create_order",
        "duration_ms": 5000,
        "params": {"delay_ms": 100}
    })
    assert res.status_code == 200
    data = res.json()
    assert data["ok"] is True
    assert data["fault"]["fault_id"] == "f-test-lat"

    # Disarm
    dis_res = client.delete("/api/chaos/faults/f-test-lat")
    assert dis_res.status_code == 200
    assert dis_res.json()["ok"] is True


def test_kill_switch_reset():
    """Test global kill switch reset."""
    client.post("/api/chaos/faults", json={
        "fault_id": "f-test-1", "type": "bound_breach", "target_route": "/tools/submit_proposal"
    })
    res = client.post("/api/chaos/reset")
    assert res.status_code == 200
    assert res.json()["ok"] is True
    assert res.json()["disarmed_count"] >= 0


def test_drill_duplicate_storm():
    """Drill 1: DUPLICATE_STORM -> 1 order created, replays cached."""
    verdict = asyncio.run(scenario_runner.run_drill("DUPLICATE_STORM"))
    assert verdict.outcome == "SURVIVED"
    i1 = next(inv for inv in verdict.invariants if inv.id == "I1")
    assert i1.held is True


def test_drill_price_flip():
    """Drill 2: PRICE_FLIP -> 409 PRICE_STALE -> fresh quote -> re-sign -> SURVIVED."""
    verdict = asyncio.run(scenario_runner.run_drill("PRICE_FLIP"))
    assert verdict.outcome == "SURVIVED"
    i6 = next(inv for inv in verdict.invariants if inv.id == "I6")
    assert i6.held is True


def test_drill_latency_timeout():
    """Drill 3: LATENCY_TIMEOUT -> retry same IdemKey -> SURVIVED."""
    verdict = asyncio.run(scenario_runner.run_drill("LATENCY_TIMEOUT"))
    assert verdict.outcome == "SURVIVED"


def test_drill_webhook_blackhole():
    """Drill 4: WEBHOOK_BLACKHOLE -> deduplication -> SURVIVED."""
    verdict = asyncio.run(scenario_runner.run_drill("WEBHOOK_BLACKHOLE"))
    assert verdict.outcome == "SURVIVED"
    i3 = next(inv for inv in verdict.invariants if inv.id == "I3")
    assert i3.held is True


def test_drill_last_unit_race():
    """Drill 5: LAST_UNIT_RACE -> 1 approved, 2 OUT_OF_STOCK -> SURVIVED."""
    verdict = asyncio.run(scenario_runner.run_drill("LAST_UNIT_RACE"))
    assert verdict.outcome == "SURVIVED"


def test_drill_agent_crash():
    """Drill 6: AGENT_CRASH -> TTL release -> stock restored -> SURVIVED."""
    verdict = asyncio.run(scenario_runner.run_drill("AGENT_CRASH"))
    assert verdict.outcome == "SURVIVED"
    i5 = next(inv for inv in verdict.invariants if inv.id == "I5")
    assert i5.held is True
