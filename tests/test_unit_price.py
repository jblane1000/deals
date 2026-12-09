"""Tests for unit-price sorting, per-unit watchlist matching, and v1.1 SQLite migration."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import flipp
from app.main import app
from tests.conftest import login_as


def _olive_oil_fixture_wrong_order() -> list[dict[str, Any]]:
    """Return the olive-oil rows in deliberately wrong order (null-unit first, then high unit)."""
    return [
        {
            "name": "Metro Imported Olive Oil",
            "price": 8.99,
            "was": None,
            "discount_pct": None,
            "merchant": "Metro",
            "type": "flyer",
            "valid_to": "2026-11-30T00:00:00+00:00",
            "category": "Pantry",
            "sale_story": None,
            "unit_price": None,
            "unit": None,
        },
        {
            "name": "Healthy Planet Extra Virgin Olive Oil 250 mL",
            "price": 6.49,
            "was": None,
            "discount_pct": 10,
            "merchant": "Healthy Planet",
            "type": "flyer",
            "valid_to": "2026-11-30T00:00:00+00:00",
            "category": "Pantry",
            "sale_story": None,
            "unit_price": 25.96,
            "unit": "L",
        },
        {
            "name": "No Frills Extra Virgin Olive Oil 750 mL",
            "price": 6.99,
            "was": 9.99,
            "discount_pct": 30,
            "merchant": "No Frills",
            "type": "flyer",
            "valid_to": "2026-11-30T00:00:00+00:00",
            "category": "Pantry",
            "sale_story": None,
            "unit_price": 9.32,
            "unit": "L",
        },
    ]


def _patch_olive_oil_flipp(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_search(query: str, postal: str, sort: str = "unit-price-asc") -> flipp.FlippResult:
        return flipp.FlippResult(
            items=_olive_oil_fixture_wrong_order(),
            degraded=False,
            stale=False,
            fetched_at="2026-11-23T12:00:00+00:00",
            error=None,
        )

    monkeypatch.setattr(flipp, "search", fake_search)


def test_sort_items_unit_price_and_variants() -> None:
    items = _olive_oil_fixture_wrong_order()
    original_merchants = [row["merchant"] for row in items]

    by_unit = flipp.sort_items(items, "unit-price-asc")
    assert [row["merchant"] for row in by_unit] == ["No Frills", "Healthy Planet", "Metro"]
    # Input list is never mutated in place
    assert [row["merchant"] for row in items] == original_merchants

    by_price_asc = flipp.sort_items(items, "price-asc")
    assert [row["merchant"] for row in by_price_asc] == ["Healthy Planet", "No Frills", "Metro"]

    by_price_desc = flipp.sort_items(items, "price-desc")
    assert [row["merchant"] for row in by_price_desc] == ["Metro", "No Frills", "Healthy Planet"]

    by_discount = flipp.sort_items(items, "discount-desc")
    assert [row["merchant"] for row in by_discount] == ["No Frills", "Healthy Planet", "Metro"]

    by_relevancy = flipp.sort_items(items, "relevancy")
    assert [row["merchant"] for row in by_relevancy] == original_merchants
    assert by_relevancy is not items


def test_sort_items_nulls_never_cheapest_and_tiebreaks() -> None:
    items = [
        {"name": "Cheap No Size", "price": 1.00, "unit_price": None, "discount_pct": None},
        {"name": "No Price No Size", "price": None, "unit_price": None, "discount_pct": None},
        {"name": "Tied B", "price": 5.00, "unit_price": 10.0, "discount_pct": 20},
        {"name": "Tied A Lower Pack", "price": 4.00, "unit_price": 10.0, "discount_pct": 20},
        {"name": "Tied A Higher Name", "price": 4.00, "unit_price": 10.0, "discount_pct": 20},
    ]

    by_unit = flipp.sort_items(items, "unit-price-asc")
    assert [row["name"] for row in by_unit] == [
        "Tied A Higher Name",
        "Tied A Lower Pack",
        "Tied B",
        "Cheap No Size",
        "No Price No Size",
    ]

    by_discount = flipp.sort_items(items, "discount-desc")
    assert [row["name"] for row in by_discount[:3]] == [
        "Tied A Higher Name",
        "Tied A Lower Pack",
        "Tied B",
    ]


def test_api_deals_sorts_even_when_flipp_returns_wrong_order(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_olive_oil_flipp(monkeypatch)
    login_as(client, "jason", "pass1234")

    resp_default = client.get("/api/deals?q=olive+oil")
    assert resp_default.status_code == 200
    rows_default = resp_default.json()
    assert [r["merchant"] for r in rows_default] == ["No Frills", "Healthy Planet", "Metro"]
    assert rows_default[0]["unit_price"] == 9.32
    assert rows_default[0]["unit"] == "L"
    assert rows_default[2]["unit_price"] is None
    assert rows_default[2]["unit"] is None

    resp_price = client.get("/api/deals?q=olive+oil&sort=price-asc")
    assert resp_price.status_code == 200
    rows_price = resp_price.json()
    assert [r["merchant"] for r in rows_price] == ["Healthy Planet", "No Frills", "Metro"]

    resp_rel = client.get("/api/deals?q=olive+oil&sort=relevancy")
    assert resp_rel.status_code == 200
    rows_rel = resp_rel.json()
    assert [r["merchant"] for r in rows_rel] == ["Metro", "Healthy Planet", "No Frills"]


def test_watchlist_unit_price_vs_absolute_price_rules(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_olive_oil_flipp(monkeypatch)
    login_as(client, "jason", "pass1234")

    # 1. Only target_price=7.50 -> price_absolute meets $6.49 pack while reporting 9.32/L
    r1 = client.post("/api/watchlist", json={"name": "olive oil", "target_price": 7.50})
    assert r1.status_code == 201
    assert r1.json()["target_unit_price"] is None
    assert r1.json()["target_unit"] is None

    # 2. target_unit_price=10.00 + target_unit="L" -> unit_price meets 9.32/L
    r2 = client.post(
        "/api/watchlist",
        json={
            "name": "olive oil",
            "target_price": 7.50,
            "target_unit_price": 10.00,
            "target_unit": "L",
        },
    )
    assert r2.status_code == 201

    # 3. target_unit_price=8.00 + target_unit="L" -> unit_price False (9.32 > 8.00)
    r3 = client.post(
        "/api/watchlist",
        json={
            "name": "olive oil",
            "target_price": 7.50,
            "target_unit_price": 8.00,
            "target_unit": "L",
        },
    )
    assert r3.status_code == 201

    # 4. Unit mismatch ("kg" vs "L") -> falls through to price_absolute
    r4 = client.post(
        "/api/watchlist",
        json={
            "name": "olive oil",
            "target_price": 7.50,
            "target_unit_price": 10.00,
            "target_unit": "kg",
        },
    )
    assert r4.status_code == 201

    # 5. Literal unit mismatch ("mL" vs "L") -> no conversion, falls through to price_absolute
    r5 = client.post(
        "/api/watchlist",
        json={
            "name": "olive oil",
            "target_price": 7.50,
            "target_unit_price": 10.00,
            "target_unit": "mL",
        },
    )
    assert r5.status_code == 201

    # 6. Case-insensitive + stripped unit (" l ") matches "L"
    r6 = client.post(
        "/api/watchlist",
        json={
            "name": "olive oil",
            "target_price": 7.50,
            "target_unit_price": 10.00,
            "target_unit": " l ",
        },
    )
    assert r6.status_code == 201
    assert r6.json()["target_unit"] == "l"

    # 7. Blank target_unit stored as NULL; unit target compares against any unit
    r7 = client.post(
        "/api/watchlist",
        json={
            "name": "olive oil",
            "target_price": 7.50,
            "target_unit_price": 10.00,
            "target_unit": "   ",
        },
    )
    assert r7.status_code == 201
    assert r7.json()["target_unit"] is None

    matches_resp = client.get("/api/watchlist/matches")
    assert matches_resp.status_code == 200
    rows = matches_resp.json()
    assert len(rows) == 7

    expected_keys = {
        "id",
        "name",
        "target_price",
        "target_unit_price",
        "target_unit",
        "best_by_unit",
        "best_by_price",
        "meets_target",
        "basis",
    }
    for row in rows:
        assert set(row.keys()) == expected_keys
        assert row["best_by_unit"]["merchant"] == "No Frills"
        assert row["best_by_unit"]["unit_price"] == 9.32
        assert row["best_by_unit"]["unit"] == "L"
        assert row["best_by_price"]["merchant"] == "Healthy Planet"
        assert row["best_by_price"]["price"] == 6.49
        assert row["best_by_price"]["unit_price"] == 25.96

    # Row 1: absolute price only
    assert rows[0]["basis"] == "price_absolute"
    assert rows[0]["meets_target"] is True

    # Row 2: unit target 10.00/L
    assert rows[1]["basis"] == "unit_price"
    assert rows[1]["meets_target"] is True

    # Row 3: unit target 8.00/L
    assert rows[2]["basis"] == "unit_price"
    assert rows[2]["meets_target"] is False

    # Row 4: unit mismatch kg -> falls back to price_absolute
    assert rows[3]["basis"] == "price_absolute"
    assert rows[3]["meets_target"] is True

    # Row 5: literal mismatch mL -> falls back to price_absolute
    assert rows[4]["basis"] == "price_absolute"
    assert rows[4]["meets_target"] is True

    # Row 6: case-insensitive match "l" vs "L"
    assert rows[5]["basis"] == "unit_price"
    assert rows[5]["meets_target"] is True

    # Row 7: NULL target_unit compares against best_by_unit
    assert rows[6]["basis"] == "unit_price"
    assert rows[6]["meets_target"] is True

    # SSR watchlist page shows unit target when present
    ssr_resp = client.get("/watchlist")
    assert ssr_resp.status_code == 200
    assert "Target $10.00/L" in ssr_resp.text


def test_watchlist_migration_on_pre_v11_db(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "pre_v11.db"
    conn = sqlite3.connect(db_file)
    try:
        conn.executescript(
            """
            CREATE TABLE household (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL
            );
            CREATE TABLE watchlist (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                household_id INTEGER NOT NULL REFERENCES household(id),
                name TEXT NOT NULL,
                target_price REAL NOT NULL,
                created_at TEXT NOT NULL
            );
            INSERT INTO household (id, name) VALUES (1, 'LegacyHouse');
            INSERT INTO watchlist (household_id, name, target_price, created_at)
            VALUES (1, 'olive oil', 7.50, '2026-11-01T00:00:00+00:00');
            """
        )
        conn.commit()
    finally:
        conn.close()

    monkeypatch.setenv("DEALS_DB", str(db_file))

    # First boot applies ALTER TABLE migration
    with TestClient(app):
        pass

    # Second boot must be a clean no-op
    with TestClient(app):
        pass

    check = sqlite3.connect(db_file)
    check.row_factory = sqlite3.Row
    try:
        cols = {row["name"] for row in check.execute("PRAGMA table_info(watchlist)").fetchall()}
        assert "target_unit_price" in cols
        assert "target_unit" in cols
        price_col = next(
            row
            for row in check.execute("PRAGMA table_info(watchlist)").fetchall()
            if row["name"] == "target_price"
        )
        assert price_col["notnull"] == 0

        rows = check.execute(
            "SELECT name, target_price, target_unit_price, target_unit FROM watchlist"
        ).fetchall()
        assert len(rows) == 1
        assert rows[0]["name"] == "olive oil"
        assert rows[0]["target_price"] == 7.50
        assert rows[0]["target_unit_price"] is None
        assert rows[0]["target_unit"] is None

        check.execute(
            "INSERT INTO watchlist (household_id, name, target_price, target_unit_price, "
            "target_unit, created_at) VALUES (1, 'dish soap', NULL, 1.10, 'L', "
            "'2026-11-23T00:00:00+00:00')"
        )
        check.commit()
        null_row = check.execute(
            "SELECT target_price FROM watchlist WHERE name = 'dish soap'"
        ).fetchone()
        assert null_row is not None
        assert null_row["target_price"] is None
    finally:
        check.close()

def test_ci_gate_proof() -> None:
    assert 1 == 2, "deliberate failure to prove the CI gate bites"
