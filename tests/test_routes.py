"""Route and end-to-end HTTP integration tests using TestClient."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import db, flipp
from tests.conftest import login_as


def _patch_flipp_with_fixture(
    monkeypatch: pytest.MonkeyPatch,
    milk_fixture_raw: str,
) -> None:
    parsed = flipp.parse_flipp_payload(milk_fixture_raw)

    def fake_search(query: str, postal: str, sort: str = "unit-price-asc") -> flipp.FlippResult:
        return flipp.FlippResult(
            items=parsed,
            degraded=False,
            stale=False,
            fetched_at="2026-11-23T12:00:00+00:00",
            error=None,
        )

    monkeypatch.setattr(flipp, "search", fake_search)


def test_healthz_and_auth_enforcement(client: TestClient) -> None:
    health = client.get("/healthz")
    assert health.status_code == 200
    assert health.json() == {"ok": True}

    for page in ("/", "/list", "/watchlist"):
        resp = client.get(page, follow_redirects=False)
        assert resp.status_code == 303
        assert resp.headers["location"] == "/login"

    for api_path in ("/api/deals?q=milk", "/api/lists", "/api/watchlist", "/api/history?item=milk"):
        resp = client.get(api_path)
        assert resp.status_code == 401

    bad_login = client.post(
        "/login",
        data={"username": "jason", "password": "wrong-password"},
        follow_redirects=False,
    )
    assert bad_login.status_code == 401
    assert "Invalid username or password" in bad_login.text


def test_full_user_workflow_and_isolation(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    milk_fixture_raw: str,
) -> None:
    _patch_flipp_with_fixture(monkeypatch, milk_fixture_raw)

    # User 1 logs in and searches
    login_as(client, "jason", "pass1234")
    assert client.get("/").status_code == 200

    deals_resp = client.get("/api/deals?q=milk&sort=invalid-sort")
    assert deals_resp.status_code == 200
    assert deals_resp.headers["X-Deals-Degraded"] == "false"
    deals = deals_resp.json()
    assert len(deals) == 3
    assert deals[0]["degraded"] is False

    # Argument injection rejected with 400
    assert client.get("/api/deals?q=--raw").status_code == 400

    # Price history recorded during search
    hist_resp = client.get("/api/history?item=NEILSON")
    assert hist_resp.status_code == 200
    hist_rows = hist_resp.json()
    assert len(hist_rows) == 1
    assert hist_rows[0]["price"] == 4.98

    # Shared + personal list CRUD
    lists_resp = client.get("/api/lists")
    assert lists_resp.status_code == 200
    lists = lists_resp.json()
    shared_list = next(lst for lst in lists if lst["kind"] == "shared")
    jason_personal = next(lst for lst in lists if lst["kind"] == "personal")

    # Missing required field returns 422
    assert client.post("/api/list/items", json={"list_id": shared_list["id"]}).status_code == 422

    add_resp = client.post(
        "/api/list/items",
        json={"list_id": shared_list["id"], "name": "milk", "qty": "4L", "note": "2%"},
    )
    assert add_resp.status_code == 201
    added = add_resp.json()
    assert added["checked"] is False

    patch_resp = client.patch(
        f"/api/list/items/{added['id']}",
        json={"checked": True},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["checked"] is True

    # Watchlist above and below target price (fixture min price is 4.98)
    w_above = client.post("/api/watchlist", json={"name": "milk", "target_price": 5.50})
    w_below = client.post("/api/watchlist", json={"name": "skim milk", "target_price": 4.50})
    assert w_above.status_code == 201
    assert w_below.status_code == 201

    matches_resp = client.get("/api/watchlist/matches")
    assert matches_resp.status_code == 200
    matches = {row["name"]: row for row in matches_resp.json()}
    assert matches["milk"]["basis"] == "price_absolute"
    assert matches["milk"]["meets_target"] is True
    assert matches["milk"]["best_by_price"]["price"] == 4.98
    assert matches["milk"]["best_by_unit"]["unit_price"] == 1.25
    assert matches["skim milk"]["basis"] == "price_absolute"
    assert matches["skim milk"]["meets_target"] is False
    assert matches["skim milk"]["best_by_price"]["price"] == 4.98
    assert matches["skim milk"]["best_by_unit"]["unit_price"] == 1.25

    # Postal override validation & update
    assert client.post("/api/user/postal", json={"postal_code": "INVALID!"}).status_code == 422
    postal_ok = client.post("/api/user/postal", json={"postal_code": "k1a 0b1"})
    assert postal_ok.status_code == 200
    assert postal_ok.json() == {"postal_code": "K1A0B1"}

    # List HTML page renders without error
    assert client.get("/list").status_code == 200
    assert client.get("/watchlist").status_code == 200

    # User 2 logs in: sees shared item, cannot add to User 1's personal list, can delete shared item
    logout_resp = client.get("/logout", follow_redirects=False)
    assert logout_resp.status_code == 303
    login_as(client, "zhanna", "pass5678")

    zhanna_lists = client.get("/api/lists").json()
    zhanna_shared = next(lst for lst in zhanna_lists if lst["kind"] == "shared")
    assert any(item["id"] == added["id"] for item in zhanna_shared["items"])

    forbidden = client.post(
        "/api/list/items",
        json={"list_id": jason_personal["id"], "name": "sneaky"},
    )
    assert forbidden.status_code == 403

    del_resp = client.delete(f"/api/list/items/{added['id']}")
    assert del_resp.status_code == 204


def test_watchlist_matches_reports_degraded_when_flipp_fails(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def failing_search(query: str, postal: str, sort: str = "unit-price-asc") -> flipp.FlippResult:
        return flipp.FlippResult(
            items=[],
            degraded=True,
            stale=False,
            fetched_at="2026-11-23T12:00:00+00:00",
            error="flipp failed",
        )

    monkeypatch.setattr(flipp, "search", failing_search)
    login_as(client, "jason", "pass1234")
    client.post("/api/watchlist", json={"name": "butter", "target_price": 5.0})

    resp = client.get("/api/watchlist/matches")
    assert resp.status_code == 200
    rows: list[dict[str, Any]] = resp.json()
    assert len(rows) == 1
    assert rows[0]["best_by_unit"] is None
    assert rows[0]["best_by_price"] is None
    assert rows[0]["basis"] == "price_absolute"
    assert rows[0]["meets_target"] is False
    assert rows[0]["degraded"] is True


def _failing_flipp_result(error: str) -> flipp.FlippResult:
    """Build a degraded, non-stale flipp result for source-failure tests."""
    return flipp.FlippResult(
        items=[],
        degraded=True,
        stale=False,
        fetched_at="2026-11-23T12:00:00+00:00",
        error=error,
    )


def test_api_deals_returns_503_when_source_fails_and_cache_is_empty(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    error = "flipp execution failed: [Errno 2] No such file or directory: 'flipp'"

    def failing_search(query: str, postal: str, sort: str = "unit-price-asc") -> flipp.FlippResult:
        return _failing_flipp_result(error)

    monkeypatch.setattr(flipp, "search", failing_search)
    login_as(client, "jason", "pass1234")

    resp = client.get("/api/deals?q=milk")
    assert resp.status_code == 503
    assert resp.headers["X-Deals-Degraded"] == "true"
    assert resp.headers["X-Deals-Stale"] == "false"
    body = resp.json()
    assert body["code"] == "deals_source_unavailable"
    assert body["error"] == error


def test_api_deals_serves_stale_cache_with_200_when_source_fails(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    milk_fixture_raw: str,
) -> None:
    parsed = flipp.parse_flipp_payload(milk_fixture_raw)
    login_as(client, "jason", "pass1234")

    with db.db_session() as conn:
        conn.execute(
            "INSERT INTO deals_cache (query_key, postal, payload_json, fetched_at) "
            "VALUES (?, ?, ?, ?)",
            (
                flipp.make_query_key("milk", "unit-price-asc"),
                "M5V3A8",
                json.dumps(parsed),
                "2026-11-01T00:00:00+00:00",
            ),
        )

    def failing_search(query: str, postal: str, sort: str = "unit-price-asc") -> flipp.FlippResult:
        return _failing_flipp_result("flipp timed out")

    monkeypatch.setattr(flipp, "search", failing_search)

    resp = client.get("/api/deals?q=milk")
    assert resp.status_code == 200
    assert resp.headers["X-Deals-Degraded"] == "true"
    assert resp.headers["X-Deals-Stale"] == "true"
    rows: list[dict[str, Any]] = resp.json()
    assert len(rows) == 3
    assert all(row["degraded"] is True for row in rows)


def test_watchlist_accepts_unit_only_target(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    milk_fixture_raw: str,
) -> None:
    _patch_flipp_with_fixture(monkeypatch, milk_fixture_raw)
    login_as(client, "jason", "pass1234")

    resp = client.post(
        "/api/watchlist",
        json={"name": "olive oil", "target_unit_price": 2.0, "target_unit": "L"},
    )
    assert resp.status_code == 201
    created = resp.json()
    assert created["target_price"] is None
    assert created["target_unit_price"] == 2.0
    assert created["target_unit"] == "L"

    listed = client.get("/api/watchlist").json()
    assert listed[0]["target_price"] is None

    matches = client.get("/api/watchlist/matches").json()
    assert len(matches) == 1
    assert matches[0]["target_price"] is None
    assert matches[0]["basis"] == "unit_price"
    assert matches[0]["meets_target"] is True

    page = client.get("/watchlist")
    assert page.status_code == 200
    assert "Target $2.00/L" in page.text


def test_watchlist_rejects_staple_without_any_target(client: TestClient) -> None:
    login_as(client, "jason", "pass1234")

    resp = client.post("/api/watchlist", json={"name": "olive oil"})
    assert resp.status_code == 422
    assert "target_price" in resp.json()["detail"]

    unit_only_hint = client.post("/api/watchlist", json={"name": "soap", "target_unit": "L"})
    assert unit_only_hint.status_code == 422
