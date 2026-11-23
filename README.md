# deals

Standalone household flyer search, shared/personal shopping lists, staple target watchlist, and flyer price history built with FastAPI, Jinja2, SQLite, and vanilla JS/CSS.

## Features

- **Deals search** (`/`): Searches local flyers and ecom listings via `flipp`. Defaults to `sort=unit-price-asc` (lowest `unit_price` first, rows without a parsed unit price placed last by raw price); use `sort=price-asc` when you specifically want the cheapest pack price. Also supports `price-desc`, `discount-desc`, and `relevancy`.
- **Staple watchlist** (`/watchlist`): Tracks household staples with an optional pack `target_price` and optional `target_unit_price` + `target_unit` (e.g. `$12.00/L`); at least one of the two targets is required. `/api/watchlist/matches` returns both `best_by_unit` and `best_by_price`, plus `basis` (`"unit_price"`, `"price_absolute"`, or `null`) so per-unit value and cheapest-pack price are never conflated.
- **Shared & personal lists** (`/list`): One shared household list plus per-user personal lists, annotated with cheapest current flyer/ecom prices.
- **Price history** (`/api/history`): Automatically records observed flyer prices on search and deduplicates by `(item_name, merchant, price, valid_to)`.
- **Two-user auth**: Signed `HttpOnly` session cookies and `scrypt` password hashes; per-user postal code overrides.

## Environment Variables

| Variable | Required | Description |
| --- | --- | --- |
| `DEALS_SECRET` | Yes | Secret key used to sign session cookies. App refuses to start if empty. |
| `DEALS_POSTAL` | Yes | Default household postal/ZIP code (e.g. `M5V3A8`). |
| `DEALS_USERS` | First boot | Comma-separated `name:password` pairs seeded when `user` table is empty. |
| `DEALS_DB` | No | Path to SQLite database file (default: `data/deals.db`). |
| `DEALS_HOUSEHOLD` | No | Household name created during first-boot seeding (default: `Household`). |

## Running Locally

```bash
/usr/bin/python3.12 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt

export DEALS_SECRET="change-me-to-a-long-random-string"
export DEALS_POSTAL="M5V3A8"
export DEALS_USERS="alice:examplepass,bob:examplepass"
uvicorn app.main:app --host 127.0.0.1 --port 8090
```

## Running with Docker Compose

`docker-compose.yml` binds exclusively to `127.0.0.1:8090` so Docker does not bypass the host firewall.

```bash
docker compose up --build
```

Ensure the `flipp` CLI is available on `PATH` (or mounted into the container) for live searches.

## Flipp Caveat

`flipp` is a reverse-engineered client for Flipp's private API and **will break if the upstream API changes**. To remain usable when `flipp` fails, times out (30s hard limit), or returns unexpected output:

- Every successful search is cached in SQLite (`deals_cache`) for 30 minutes per `(query, sort, postal)`.
- If a live `flipp` call fails after TTL expiry, the cached payload is served with `degraded: true` and a visible warning banner in the UI.
- If no cached payload exists, `/api/deals` returns HTTP 503 with `code: "deals_source_unavailable"` and the underlying error, and the UI shows a source-unavailable banner instead of an empty result list.
