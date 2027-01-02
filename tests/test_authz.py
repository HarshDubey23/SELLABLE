"""Tests for apps.api.deps.require_api_key."""
import pytest
from fastapi import HTTPException

from apps.api.deps import require_api_key


def test_require_api_key_accepts_matching_ascii_key(monkeypatch):
    monkeypatch.setenv("APP_API_KEY", "secret-key")
    assert require_api_key("secret-key") is None


def test_require_api_key_accepts_matching_non_ascii_key(monkeypatch):
    key = "cl\u00e9-secr\u00e8te"
    monkeypatch.setenv("APP_API_KEY", key)
    assert require_api_key(key) is None


def test_require_api_key_rejects_missing_key(monkeypatch):
    monkeypatch.setenv("APP_API_KEY", "secret-key")
    with pytest.raises(HTTPException) as exc_info:
        require_api_key(None)
    assert exc_info.value.status_code == 401


def test_require_api_key_rejects_wrong_ascii_key(monkeypatch):
    monkeypatch.setenv("APP_API_KEY", "secret-key")
    with pytest.raises(HTTPException) as exc_info:
        require_api_key("wrong-key")
    assert exc_info.value.status_code == 401


def test_require_api_key_rejects_non_ascii_key(monkeypatch):
    monkeypatch.setenv("APP_API_KEY", "secret-key")
    with pytest.raises(HTTPException) as exc_info:
        require_api_key("bad\u00e9key")
    assert exc_info.value.status_code == 401
