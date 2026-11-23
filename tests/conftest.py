"""Shared pytest fixtures for the deals test suite."""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.main import app

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture(autouse=True)
def isolated_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> None:
    """Provide isolated SQLite DB, test env vars, and block real subprocess calls unless live."""
    is_live = request.node.get_closest_marker("live") is not None
    monkeypatch.setenv("DEALS_DB", str(tmp_path / "deals_test.db"))
    monkeypatch.setenv("DEALS_SECRET", "test-only-signing-secret-do-not-use-in-prod")
    monkeypatch.setenv("DEALS_USERS", "jason:pass1234,zhanna:pass5678")
    monkeypatch.setenv("DEALS_HOUSEHOLD", "TestHouse")
    if not is_live:
        monkeypatch.setenv("DEALS_POSTAL", "M5V3A8")

        def _blocked_subprocess(*args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("subprocess/network calls are blocked in default tests")

        monkeypatch.setattr(subprocess, "run", _blocked_subprocess)


@pytest.fixture
def client() -> Iterator[TestClient]:
    """Return a FastAPI TestClient with lifespan initialized."""
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def milk_fixture_raw() -> str:
    """Return raw JSON string from the captured milk fixture."""
    return (FIXTURES_DIR / "flipp_search_milk.json").read_text(encoding="utf-8")


@pytest.fixture
def malformed_fixture_raw() -> str:
    """Return invalid JSON text from the malformed fixture."""
    return (FIXTURES_DIR / "flipp_malformed.json").read_text(encoding="utf-8")


def login_as(client: TestClient, username: str, password: str) -> None:
    """Authenticate the given TestClient as username."""
    resp = client.post(
        "/login",
        data={"username": username, "password": password},
        follow_redirects=False,
    )
    assert resp.status_code == 303
