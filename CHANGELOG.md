# Changelog

## Unreleased

- Compare deals by unit price (`unit-price-asc` default, nulls last) inside the app instead of relying on `flipp` ordering, while preserving `sort=price-asc` for cheapest pack.
- Added optional `target_unit_price` and `target_unit` fields to watchlist staples (via idempotent SQLite migration) and updated `/api/watchlist/matches` and the watchlist UI to return `best_by_unit`, `best_by_price`, and `basis` (`"unit_price"` or `"price_absolute"`).
- `/api/deals` now returns HTTP 503 with `code: "deals_source_unavailable"` and the underlying error when a live fetch fails and no cached payload exists; the UI shows a source-unavailable banner. Stale cached data still returns 200 with `degraded: true`.
- `watchlist.target_price` is now optional. `POST /api/watchlist` requires at least one of `target_price` or `target_unit_price`, and legacy tables with `target_price NOT NULL` are rebuilt by the migration.
