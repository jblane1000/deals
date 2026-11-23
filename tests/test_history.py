"""Unit tests for flyer price_history recording and deduplication."""

from __future__ import annotations

from app import db, flipp


def test_price_history_dedupes_observations(milk_fixture_raw: str) -> None:
    db.init_db()
    items = flipp.parse_flipp_payload(milk_fixture_raw)
    # Append an ecom item (should not be recorded) and a flyer item without valid_to
    items.append(
        {
            "name": "Online Milk",
            "price": 9.99,
            "merchant": "OnlineMart",
            "type": "ecom",
            "valid_to": None,
            "unit": None,
        }
    )
    items.append(
        {
            "name": "No-Expiry Flyer Milk",
            "price": 3.99,
            "merchant": "Corner Grocer",
            "type": "flyer",
            "valid_to": None,
            "unit": "L",
        }
    )

    with db.db_session() as conn:
        first_inserted = flipp.record_price_history(
            conn, items, observed_at="2026-11-23T12:00:00+00:00"
        )
        second_inserted = flipp.record_price_history(
            conn, items, observed_at="2026-11-23T12:15:00+00:00"
        )

        rows = conn.execute(
            "SELECT item_name, merchant, price, valid_to FROM price_history ORDER BY id ASC"
        ).fetchall()

    assert first_inserted == 4
    assert second_inserted == 0
    assert len(rows) == 4
    assert all(row["item_name"] != "Online Milk" for row in rows)
