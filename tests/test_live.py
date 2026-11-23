"""Live network test hitting real flipp (disabled unless DEALS_NET=1)."""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from app import flipp
from app.main import app
from tests.conftest import login_as


@pytest.mark.live
@pytest.mark.skipif(os.environ.get("DEALS_NET") != "1", reason="live network test")
def test_live_flipp_search() -> None:
    postal = os.environ.get("DEALS_POSTAL", "").strip() or "M5V3A8"
    result = flipp.search("milk", postal, "unit-price-asc")
    assert result.degraded is False
    assert isinstance(result.items, list)
    assert len(result.items) > 0
    first = result.items[0]
    assert isinstance(first, dict)
    assert first.get("name")
    assert first.get("price") is not None


@pytest.mark.live
@pytest.mark.skipif(os.environ.get("DEALS_NET") != "1", reason="live network test")
def test_live_olive_oil_unit_price_order(monkeypatch: pytest.MonkeyPatch) -> None:
    postal = os.environ.get("DEALS_POSTAL", "").strip() or "M5V3A8"
    monkeypatch.setenv("DEALS_POSTAL", postal)
    with TestClient(app) as client:
        login_as(client, "jason", "pass1234")
        resp = client.get("/api/deals?q=olive%20oil")
        assert resp.status_code == 200
        assert resp.headers.get("X-Deals-Degraded") == "false"
        rows = resp.json()
        assert isinstance(rows, list)
        assert len(rows) > 0

        saw_null = False
        unit_prices: list[float] = []
        for row in rows:
            up = row.get("unit_price")
            if up is None:
                saw_null = True
            else:
                assert not saw_null, "non-null unit_price appeared after a null unit_price"
                unit_prices.append(float(up))

        assert len(unit_prices) >= 1, "expected at least one olive oil deal with a unit_price"
        assert unit_prices == sorted(unit_prices)
