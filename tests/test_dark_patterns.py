"""Unit and endpoint tests for apps.api.guardrails.dark_patterns."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from apps.api.guardrails.dark_patterns import DarkPatternBlocked, assert_allows, scan_copy


@pytest.mark.parametrize(("text", "expected_category"), [
    ("Only 2 left", "fake_scarcity"),
    ("Deal expires tonight", "false_urgency"),
    ("Only two left", "fake_scarcity"),
    ("Only 2 pieces left", "fake_scarcity"),
    ("Offer ends in 2 hours", "false_urgency"),
    ("Limited time only", "false_urgency"),
    ("12 people are looking at this right now", "fake_scarcity"),
    ("3 people have this in their cart", "fake_scarcity"),
    ("Limited-time offer", "false_urgency"),
    ("For a limited time", "false_urgency"),
])
def test_scan_copy_blocks_pressure_phrases(text: str, expected_category: str):
    result = scan_copy(text)
    assert result["verdict"] == "block"
    categories = {flag["category"] for flag in result["flags"]}
    assert expected_category in categories
    with pytest.raises(DarkPatternBlocked):
        assert_allows(text)


@pytest.mark.parametrize("text", [
    "payment link expires in 24 hours",
    "This sale runs until 5 January",
    "Only one left-handed bat in this range",
    "Limited time warranty of 6 months",
])
def test_scan_copy_allows_honest_deadlines_and_product_copy(text: str):
    result = scan_copy(text)
    assert result["verdict"] == "allow"
    assert result["flags"] == []
    assert assert_allows(text)["verdict"] == "allow"


def test_scan_copy_endpoint_blocks_pressure_and_allows_honest_copy(monkeypatch):
    from apps.api.main import app

    monkeypatch.setenv("APP_API_KEY", "test-scan-copy-key")
    headers = {"X-API-Key": "test-scan-copy-key"}
    with TestClient(app) as client:
        blocked = client.post(
            "/tools/scan_copy",
            json={"text": "Offer ends in 2 hours"},
            headers=headers,
        )
        assert blocked.status_code == 200
        assert blocked.json()["verdict"] == "block"
        assert blocked.json()["flags"][0]["category"] == "false_urgency"

        allowed = client.post(
            "/tools/scan_copy",
            json={"text": "Limited time warranty of 6 months"},
            headers=headers,
        )
        assert allowed.status_code == 200
        assert allowed.json()["verdict"] == "allow"
        assert allowed.json()["flags"] == []
