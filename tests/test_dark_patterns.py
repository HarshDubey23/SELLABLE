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


@pytest.mark.parametrize(("text", "expected_category"), [
    # One example for each pattern in the scanner, so a later change to
    # one pattern cannot silently break another.
    ("Hurry, this will not wait", "false_urgency"),
    ("Offer expires today", "false_urgency"),
    ("Only 2 left", "fake_scarcity"),
    ("These are selling fast", "fake_scarcity"),
    ("12 people are viewing this", "fake_scarcity"),
    ("Price is 499 plus taxes", "drip_pricing"),
    ("Additional charges may apply", "drip_pricing"),
    ("Free delivery, but charges apply", "bait_and_switch"),
    ("Free gift, terms apply", "bait_and_switch"),
    ("Click here to claim your reward", "interface_interference"),
    # A price claim stays blocked even dressed as an exemption, and a
    # genuine claim after an honest one is still caught.
    ("Free of charge, but terms apply", "bait_and_switch"),
    ("Interest-free, but charges apply", "bait_and_switch"),
    ("Sugar free. Free delivery, but charges apply", "bait_and_switch"),
])
def test_scan_copy_blocks_one_example_of_each_pattern(text: str, expected_category: str):
    result = scan_copy(text)
    assert result["verdict"] == "block"
    categories = {flag["category"] for flag in result["flags"]}
    assert expected_category in categories
    with pytest.raises(DarkPatternBlocked):
        assert_allows(text)


@pytest.mark.parametrize("text", [
    # "Free" meaning "without" is honest product copy (issue 703).
    "Sugar free but tasty",
    "Free from nuts, but made in a shared kitchen",
    "Gluten-free, however it is baked fresh daily",
    "Dairy free however rich and creamy",
    "Free of nuts, but made in a shared kitchen",
])
def test_scan_copy_allows_free_meaning_without(text: str):
    result = scan_copy(text)
    assert result["verdict"] == "allow"
    assert result["flags"] == []
    assert assert_allows(text)["verdict"] == "allow"
