"""Unit tests for the flipp subprocess wrapper and payload parser."""

from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace
from typing import Any

import pytest

from app import flipp


def test_flipp_parses_milk_fixture(
    monkeypatch: pytest.MonkeyPatch,
    milk_fixture_raw: str,
) -> None:
    seen_cmd: list[str] = []

    def fake_run(cmd: list[str], **kwargs: Any) -> SimpleNamespace:
        seen_cmd.extend(cmd)
        assert kwargs.get("timeout") == 30
        return SimpleNamespace(returncode=0, stdout=milk_fixture_raw, stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    res = flipp.search("milk", "M5V 3A8", "unit-price-asc")

    assert res.degraded is False
    assert res.stale is False
    assert len(res.items) == 3
    assert res.items[0]["name"] == "NEILSON TRUTASTE 1%, 2% OR SKIM MILK, 4 L"
    assert res.items[0]["price"] == 4.98
    assert res.items[0]["unit_price"] == 1.25
    assert res.items[0]["unit"] == "L"
    assert res.items[1]["unit_price"] is None
    assert res.items[2]["unit_price"] is None
    assert "--postal" in seen_cmd
    assert "M5V3A8" in seen_cmd


def test_flipp_malformed_non_json_degrades(
    monkeypatch: pytest.MonkeyPatch,
    malformed_fixture_raw: str,
) -> None:
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(returncode=0, stdout=malformed_fixture_raw, stderr=""),
    )
    res = flipp.search("milk", "M5V3A8")
    assert res.degraded is True
    assert res.items == []
    assert res.error is not None


def test_flipp_json_object_instead_of_array_degrades(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(
            returncode=0,
            stdout=json.dumps({"error": "unexpected shape"}),
            stderr="",
        ),
    )
    res = flipp.search("milk", "M5V3A8")
    assert res.degraded is True
    assert res.items == []


def test_flipp_timeout_degrades_without_raising(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_timeout(cmd: list[str], **kwargs: Any) -> Any:
        assert kwargs.get("timeout") == 30
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=30)

    monkeypatch.setattr(subprocess, "run", fake_timeout)
    res = flipp.search("milk", "M5V3A8")
    assert res.degraded is True
    assert res.items == []
    assert res.error is not None and "timed out" in res.error


def test_flipp_nonzero_exit_degrades(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(returncode=6, stdout="", stderr="network error"),
    )
    res = flipp.search("milk", "M5V3A8")
    assert res.degraded is True
    assert res.items == []


def test_flipp_bare_number_unit_price(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = json.dumps(
        [
            {
                "name": "Store Brand Butter",
                "price": 4.5,
                "was": None,
                "discount_pct": None,
                "merchant": "No Frills",
                "type": "flyer",
                "valid_to": "2026-11-30T00:00:00+00:00",
                "category": "Dairy",
                "unit_price": 9.92,
                "unit": "kg",
            }
        ]
    )
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(returncode=0, stdout=payload, stderr=""),
    )
    res = flipp.search("butter", "M5V3A8")
    assert res.degraded is False
    assert len(res.items) == 1
    assert res.items[0]["unit_price"] == 9.92
    assert res.items[0]["unit"] == "kg"


def test_flipp_rejects_dash_prefixed_query(monkeypatch: pytest.MonkeyPatch) -> None:
    called = False

    def should_not_run(*args: Any, **kwargs: Any) -> Any:
        nonlocal called
        called = True
        raise AssertionError("subprocess.run must not be called")

    monkeypatch.setattr(subprocess, "run", should_not_run)
    res = flipp.search("--raw", "M5V3A8")
    assert called is False
    assert res.degraded is True
    assert res.items == []
