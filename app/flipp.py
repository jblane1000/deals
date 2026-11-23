"""Flipp CLI subprocess wrapper, JSON parser, SQLite cache, and price history."""

from __future__ import annotations

import json
import math
import re
import sqlite3
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

CACHE_TTL_SECONDS: int = 1800
FLIPP_TIMEOUT_SECONDS: int = 30
DEFAULT_SORT: str = "unit-price-asc"
VALID_SORTS: frozenset[str] = frozenset(
    {
        "unit-price-asc",
        "price-asc",
        "price-desc",
        "discount-desc",
        "relevancy",
    }
)

_POSTAL_RE = re.compile(r"^([A-Z]\d[A-Z]\d[A-Z]\d|\d{5}(\d{4})?)$")


@dataclass
class FlippResult:
    """Result returned by a flipp search or cached lookup."""

    items: list[dict[str, Any]]
    degraded: bool
    stale: bool
    fetched_at: str
    error: str | None = None


def normalize_sort(sort: str | None) -> str:
    """Whitelist sort option to supported flipp sort modes."""
    if sort and sort in VALID_SORTS:
        return sort
    return DEFAULT_SORT


def sort_items(items: list[dict[str, Any]], sort: str = DEFAULT_SORT) -> list[dict[str, Any]]:
    """Return a new list of deal items deterministically ordered by the requested sort key."""
    clean_sort = normalize_sort(sort)
    if clean_sort == "relevancy":
        return list(items)

    def _unit_price_key(item: dict[str, Any]) -> tuple[int, float, int, float, str]:
        up = _to_float(item.get("unit_price"))
        price = _to_float(item.get("price"))
        name = str(item.get("name") or "")
        price_missing = 0 if price is not None else 1
        price_val = price if price is not None else 0.0
        if up is not None:
            return (0, up, price_missing, price_val, name)
        return (1, 0.0, price_missing, price_val, name)

    def _price_asc_key(item: dict[str, Any]) -> tuple[int, float, str]:
        price = _to_float(item.get("price"))
        name = str(item.get("name") or "")
        if price is not None:
            return (0, price, name)
        return (1, 0.0, name)

    def _price_desc_key(item: dict[str, Any]) -> tuple[int, float, str]:
        price = _to_float(item.get("price"))
        name = str(item.get("name") or "")
        if price is not None:
            return (0, -price, name)
        return (1, 0.0, name)

    def _discount_desc_key(item: dict[str, Any]) -> tuple[int, float, int, float, str]:
        disc = _to_float(item.get("discount_pct"))
        price = _to_float(item.get("price"))
        name = str(item.get("name") or "")
        disc_missing = 0 if disc is not None else 1
        disc_val = -disc if disc is not None else 0.0
        price_missing = 0 if price is not None else 1
        price_val = price if price is not None else 0.0
        return (disc_missing, disc_val, price_missing, price_val, name)

    key_fn = {
        "unit-price-asc": _unit_price_key,
        "price-asc": _price_asc_key,
        "price-desc": _price_desc_key,
        "discount-desc": _discount_desc_key,
    }[clean_sort]
    return sorted(items, key=key_fn)


def normalize_postal(postal: str | None) -> str:
    """Normalize postal/ZIP code to uppercase with spaces and hyphens removed."""
    if not postal:
        return ""
    return "".join(postal.split()).replace("-", "").upper()


def is_valid_postal(postal: str) -> bool:
    """Check whether a normalized postal/ZIP code matches Canadian or US formats."""
    return bool(_POSTAL_RE.match(normalize_postal(postal)))


def is_safe_query(query: str) -> bool:
    """Reject empty queries and option-like queries beginning with '-'."""
    cleaned = query.strip()
    return bool(cleaned) and not cleaned.startswith("-")


def make_query_key(query: str, sort: str = DEFAULT_SORT) -> str:
    """Build deterministic cache key from normalized query and sort mode."""
    return f"{query.strip().lower()}|{normalize_sort(sort)}"


def _to_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        num = float(value)
        return num if math.isfinite(num) else None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            num = float(text)
        except ValueError:
            return None
        return num if math.isfinite(num) else None
    return None


def _to_str_or_none(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def _parse_item(entry: dict[str, Any]) -> dict[str, Any]:
    raw_up = entry.get("unit_price")
    unit_price: float | None = None
    unit: str | None = _to_str_or_none(entry.get("unit"))

    if isinstance(raw_up, dict):
        unit_price = _to_float(raw_up.get("value"))
        if raw_up.get("unit") is not None:
            unit = _to_str_or_none(raw_up.get("unit"))
    elif raw_up is not None:
        unit_price = _to_float(raw_up)

    raw_discount = entry.get("discount_pct")
    discount_pct: float | int | None = None
    if not isinstance(raw_discount, bool) and isinstance(raw_discount, (int, float)):
        if math.isfinite(float(raw_discount)):
            discount_pct = raw_discount
    elif isinstance(raw_discount, str):
        parsed_disc = _to_float(raw_discount)
        if parsed_disc is not None:
            discount_pct = parsed_disc

    return {
        "name": _to_str_or_none(entry.get("name")) or "",
        "price": _to_float(entry.get("price")),
        "was": _to_float(entry.get("was")),
        "discount_pct": discount_pct,
        "merchant": _to_str_or_none(entry.get("merchant")),
        "type": _to_str_or_none(entry.get("type")),
        "valid_to": _to_str_or_none(entry.get("valid_to")),
        "category": _to_str_or_none(entry.get("category")),
        "sale_story": _to_str_or_none(entry.get("sale_story")),
        "unit_price": unit_price,
        "unit": unit,
    }


def parse_flipp_payload(raw_stdout: str) -> list[dict[str, Any]]:
    """Parse JSON array output from flipp CLI into normalized item dicts."""
    data = json.loads(raw_stdout)
    if not isinstance(data, list):
        raise ValueError("Expected JSON array from flipp")
    items: list[dict[str, Any]] = []
    for element in data:
        if isinstance(element, dict):
            items.append(_parse_item(element))
    return items


def search(query: str, postal: str, sort: str = DEFAULT_SORT) -> FlippResult:
    """Run flipp CLI search and return normalized items or a degraded result on failure."""
    now_iso = datetime.now(UTC).isoformat()
    clean_query = query.strip()
    clean_postal = normalize_postal(postal)
    clean_sort = normalize_sort(sort)

    if not is_safe_query(clean_query):
        return FlippResult(
            items=[],
            degraded=True,
            stale=False,
            fetched_at=now_iso,
            error="Invalid query",
        )
    if not clean_postal or clean_postal.startswith("-"):
        return FlippResult(
            items=[],
            degraded=True,
            stale=False,
            fetched_at=now_iso,
            error="Invalid postal code",
        )

    cmd = [
        "flipp",
        "search",
        clean_query,
        "--postal",
        clean_postal,
        "--sort",
        clean_sort,
        "--unit-price",
        "--json",
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=FLIPP_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return FlippResult(
            items=[],
            degraded=True,
            stale=False,
            fetched_at=now_iso,
            error="flipp timed out",
        )
    except OSError as exc:
        return FlippResult(
            items=[],
            degraded=True,
            stale=False,
            fetched_at=now_iso,
            error=f"flipp execution failed: {exc}",
        )

    if proc.returncode != 0:
        return FlippResult(
            items=[],
            degraded=True,
            stale=False,
            fetched_at=now_iso,
            error=f"flipp exited with status {proc.returncode}",
        )

    try:
        items = parse_flipp_payload(proc.stdout)
    except (json.JSONDecodeError, ValueError, TypeError) as exc:
        return FlippResult(
            items=[],
            degraded=True,
            stale=False,
            fetched_at=now_iso,
            error=f"Invalid flipp payload: {exc}",
        )

    return FlippResult(
        items=items,
        degraded=False,
        stale=False,
        fetched_at=now_iso,
        error=None,
    )


def _load_cached_items(payload_json: str) -> list[dict[str, Any]] | None:
    try:
        raw = json.loads(payload_json)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(raw, list):
        return None
    return [item for item in raw if isinstance(item, dict)]


def _parse_iso_dt(value: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


def cached_search(
    conn: sqlite3.Connection,
    query: str,
    postal: str,
    sort: str = DEFAULT_SORT,
    *,
    now: datetime | None = None,
) -> FlippResult:
    """Return fresh cached deals, or query flipp and fall back to stale cache on failure."""
    current_dt = now if now is not None else datetime.now(UTC)
    current_iso = current_dt.isoformat()
    clean_query = query.strip()
    clean_postal = normalize_postal(postal)
    clean_sort = normalize_sort(sort)

    if not is_safe_query(clean_query) or not clean_postal or clean_postal.startswith("-"):
        return FlippResult(
            items=[],
            degraded=True,
            stale=False,
            fetched_at=current_iso,
            error="Invalid query or postal code",
        )

    query_key = make_query_key(clean_query, clean_sort)
    row = conn.execute(
        "SELECT payload_json, fetched_at FROM deals_cache WHERE query_key = ? AND postal = ?",
        (query_key, clean_postal),
    ).fetchone()

    cached_items: list[dict[str, Any]] | None = None
    cached_fetched_at: str | None = None
    if row is not None:
        cached_items = _load_cached_items(row["payload_json"])
        cached_fetched_at = row["fetched_at"]
        fetched_dt = _parse_iso_dt(cached_fetched_at)
        if cached_items is not None and fetched_dt is not None:
            age_seconds = (current_dt - fetched_dt).total_seconds()
            if 0 <= age_seconds < CACHE_TTL_SECONDS:
                return FlippResult(
                    items=cached_items,
                    degraded=False,
                    stale=False,
                    fetched_at=cached_fetched_at,
                    error=None,
                )

    live_result = search(clean_query, clean_postal, clean_sort)
    if not live_result.degraded:
        conn.execute(
            "INSERT INTO deals_cache (query_key, postal, payload_json, fetched_at) "
            "VALUES (?, ?, ?, ?) "
            "ON CONFLICT(query_key, postal) DO UPDATE SET "
            "payload_json = excluded.payload_json, fetched_at = excluded.fetched_at",
            (query_key, clean_postal, json.dumps(live_result.items), current_iso),
        )
        conn.commit()
        return FlippResult(
            items=live_result.items,
            degraded=False,
            stale=False,
            fetched_at=current_iso,
            error=None,
        )

    if cached_items is not None and cached_fetched_at is not None:
        return FlippResult(
            items=cached_items,
            degraded=True,
            stale=True,
            fetched_at=cached_fetched_at,
            error=live_result.error,
        )

    return FlippResult(
        items=[],
        degraded=True,
        stale=False,
        fetched_at=current_iso,
        error=live_result.error,
    )


def record_price_history(
    conn: sqlite3.Connection,
    items: list[dict[str, Any]],
    observed_at: str | None = None,
) -> int:
    """Persist flyer item prices to price_history, deduplicating via UNIQUE constraint."""
    ts = observed_at or datetime.now(UTC).isoformat()
    inserted = 0
    for item in items:
        if item.get("type") != "flyer":
            continue
        name = _to_str_or_none(item.get("name"))
        price = _to_float(item.get("price"))
        if not name or price is None:
            continue
        merchant = _to_str_or_none(item.get("merchant")) or ""
        unit = _to_str_or_none(item.get("unit"))
        valid_to = _to_str_or_none(item.get("valid_to")) or ""
        cur = conn.execute(
            "INSERT OR IGNORE INTO price_history "
            "(item_name, merchant, price, unit, valid_to, observed_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (name, merchant, price, unit, valid_to, ts),
        )
        inserted += cur.rowcount
    conn.commit()
    return inserted
