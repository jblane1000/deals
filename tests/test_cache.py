"""Unit tests for SQLite deals_cache TTL and stale fallback behavior."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from app import db, flipp


def test_cache_ttl_and_stale_fallback(
    monkeypatch: pytest.MonkeyPatch,
    milk_fixture_raw: str,
) -> None:
    db.init_db()
    calls = 0
    should_fail = False

    def fake_run(cmd: list[str], **kwargs: Any) -> SimpleNamespace:
        nonlocal calls
        calls += 1
        if should_fail:
            return SimpleNamespace(returncode=6, stdout="", stderr="rate limited")
        return SimpleNamespace(returncode=0, stdout=milk_fixture_raw, stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(flipp, "CACHE_TTL_SECONDS", 1800)

    t0 = datetime(2026, 11, 23, 12, 0, 0, tzinfo=UTC)
    with db.db_session() as conn:
        # 1. Fresh miss populates cache
        r1 = flipp.cached_search(conn, "milk", "M5V3A8", "unit-price-asc", now=t0)
        assert r1.degraded is False
        assert r1.stale is False
        assert len(r1.items) == 3
        assert calls == 1

        # 2. Within TTL hits cache without calling subprocess
        r2 = flipp.cached_search(
            conn,
            "milk",
            "M5V3A8",
            "unit-price-asc",
            now=t0 + timedelta(seconds=600),
        )
        assert r2.degraded is False
        assert r2.stale is False
        assert len(r2.items) == 3
        assert calls == 1

        # 3. After TTL expiry calls subprocess again
        r3 = flipp.cached_search(
            conn,
            "milk",
            "M5V3A8",
            "unit-price-asc",
            now=t0 + timedelta(seconds=1801),
        )
        assert r3.degraded is False
        assert len(r3.items) == 3
        assert calls == 2

        # 4. After TTL expiry with failing subprocess serves stale payload marked degraded
        should_fail = True
        r4 = flipp.cached_search(
            conn,
            "milk",
            "M5V3A8",
            "unit-price-asc",
            now=t0 + timedelta(seconds=3700),
        )
        assert r4.degraded is True
        assert r4.stale is True
        assert len(r4.items) == 3
        assert calls == 3

        # 5. Cache miss with failing subprocess returns empty degraded result
        r5 = flipp.cached_search(
            conn,
            "coffee",
            "M5V3A8",
            "unit-price-asc",
            now=t0 + timedelta(seconds=3700),
        )
        assert r5.degraded is True
        assert r5.stale is False
        assert r5.items == []
        assert calls == 4
