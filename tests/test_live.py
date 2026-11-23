"""Live network test hitting real flipp (disabled unless DEALS_NET=1)."""

from __future__ import annotations

import os

import pytest

from app import flipp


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
