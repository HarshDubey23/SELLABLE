"""Eviction in apps/api/ratelimit.py (#53)."""
from __future__ import annotations

from apps.api import ratelimit


def _fill(now: float) -> None:
    for i in range(ratelimit._MAX_KEYS):
        ratelimit.allow(f"client-{i}", bucket="attack", limit=5, now=now)


def test_expired_clients_are_evicted():
    _fill(now=0)
    assert ratelimit.allow("x", bucket="attack", limit=5, now=60)
    assert len(ratelimit._buckets) == 1


def test_a_client_inside_its_window_keeps_its_count_across_eviction():
    _fill(now=0)
    for _ in range(5):
        assert ratelimit.allow("active", bucket="attack", limit=5, now=30)
    assert ratelimit.allow("x", bucket="attack", limit=5, now=60)
    assert len(ratelimit._buckets) == 2
    assert not ratelimit.allow("active", bucket="attack", limit=5, now=60)


def test_eviction_leaves_other_buckets_alone():
    assert ratelimit.allow("slow", bucket="hourly", limit=1, per_seconds=3600, now=0)
    _fill(now=0)
    assert ratelimit.allow("x", bucket="attack", limit=5, now=60)
    assert not ratelimit.allow("slow", bucket="hourly", limit=1, per_seconds=3600, now=60)
