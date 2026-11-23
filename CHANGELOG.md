# Changelog

## Unreleased

- Compare deals by unit price (`unit-price-asc` default, nulls last) inside the app instead of relying on `flipp` ordering, while preserving `sort=price-asc` for cheapest pack.
- Added optional `target_unit_price` and `target_unit` fields to watchlist staples (via idempotent SQLite migration) and updated `/api/watchlist/matches` and the watchlist UI to return `best_by_unit`, `best_by_price`, and `basis` (`"unit_price"` or `"price_absolute"`).
