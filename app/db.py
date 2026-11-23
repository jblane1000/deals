"""SQLite schema, connection management, and first-boot seeding."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from app.auth import hash_password

_WATCHLIST_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS watchlist (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    household_id INTEGER NOT NULL REFERENCES household(id),
    name TEXT NOT NULL,
    target_price REAL,
    target_unit_price REAL,
    target_unit TEXT,
    created_at TEXT NOT NULL
);
"""

_SCHEMA_SQL = (
    """
CREATE TABLE IF NOT EXISTS household (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    household_id INTEGER NOT NULL REFERENCES household(id),
    postal_code TEXT
);

CREATE TABLE IF NOT EXISTS list (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    household_id INTEGER NOT NULL REFERENCES household(id),
    owner_user_id INTEGER REFERENCES user(id),
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('shared', 'personal')),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS list_item (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    list_id INTEGER NOT NULL REFERENCES list(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    qty TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    checked INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
"""
    + _WATCHLIST_TABLE_SQL
    + """
CREATE TABLE IF NOT EXISTS price_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_name TEXT NOT NULL,
    merchant TEXT NOT NULL,
    price REAL NOT NULL,
    unit TEXT,
    valid_to TEXT NOT NULL DEFAULT '',
    observed_at TEXT NOT NULL,
    UNIQUE(item_name, merchant, price, valid_to)
);

CREATE TABLE IF NOT EXISTS deals_cache (
    query_key TEXT NOT NULL,
    postal TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (query_key, postal)
);
"""
)


def utc_now_iso() -> str:
    """Return the current UTC timestamp as an ISO-8601 string."""
    return datetime.now(UTC).isoformat()


def get_db_path() -> str:
    """Return the configured SQLite database path."""
    return os.environ.get("DEALS_DB", "").strip() or "data/deals.db"


def get_default_postal() -> str:
    """Return normalized DEALS_POSTAL (spaces and hyphens stripped, uppercase)."""
    raw = os.environ.get("DEALS_POSTAL", "")
    return "".join(raw.split()).replace("-", "").upper()


def get_connection(db_path: str | None = None) -> sqlite3.Connection:
    """Open a configured SQLite connection with Row factory and foreign keys enabled."""
    target = db_path if db_path is not None else get_db_path()
    if target != ":memory:" and not target.startswith("file:"):
        Path(target).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def db_session(db_path: str | None = None) -> Iterator[sqlite3.Connection]:
    """Context manager yielding a SQLite connection that commits/rolls back and closes."""
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def migrate_watchlist(conn: sqlite3.Connection) -> None:
    """Idempotently add v1.1 unit-price columns and relax target_price to nullable."""
    cols = {
        str(row["name"]): row for row in conn.execute("PRAGMA table_info(watchlist)").fetchall()
    }
    if "target_unit_price" not in cols:
        conn.execute("ALTER TABLE watchlist ADD COLUMN target_unit_price REAL")
    if "target_unit" not in cols:
        conn.execute("ALTER TABLE watchlist ADD COLUMN target_unit TEXT")

    target_price_col = cols.get("target_price")
    if target_price_col is not None and int(target_price_col["notnull"]):
        _rebuild_watchlist_nullable_target_price(conn)


def _rebuild_watchlist_nullable_target_price(conn: sqlite3.Connection) -> None:
    """Rebuild a legacy watchlist table whose target_price column is NOT NULL."""
    conn.execute("ALTER TABLE watchlist RENAME TO watchlist_legacy")
    conn.execute(_WATCHLIST_TABLE_SQL)
    conn.execute(
        "INSERT INTO watchlist "
        "(id, household_id, name, target_price, target_unit_price, target_unit, created_at) "
        "SELECT id, household_id, name, target_price, target_unit_price, target_unit, created_at "
        "FROM watchlist_legacy"
    )
    conn.execute("DROP TABLE watchlist_legacy")


def init_db(db_path: str | None = None) -> None:
    """Initialize all SQLite tables if they do not exist and run idempotent migrations."""
    with db_session(db_path) as conn:
        conn.executescript(_SCHEMA_SQL)
        migrate_watchlist(conn)


def seed_users_if_empty(conn: sqlite3.Connection) -> None:
    """Seed household, shared/personal lists, and users from DEALS_USERS if user table is empty."""
    row = conn.execute("SELECT COUNT(*) AS cnt FROM user").fetchone()
    if row is not None and row["cnt"] > 0:
        return

    raw_users = os.environ.get("DEALS_USERS", "").strip()
    if not raw_users:
        return

    entries: list[tuple[str, str]] = []
    for chunk in raw_users.split(","):
        item = chunk.strip()
        if not item or ":" not in item:
            continue
        username, password = item.split(":", 1)
        username = username.strip()
        if not username or not password:
            continue
        entries.append((username, password))

    if not entries:
        return

    household_name = os.environ.get("DEALS_HOUSEHOLD", "").strip() or "Household"
    now = utc_now_iso()
    cursor = conn.execute("INSERT INTO household (name) VALUES (?)", (household_name,))
    household_id = int(cursor.lastrowid)

    conn.execute(
        "INSERT INTO list (household_id, owner_user_id, name, kind, created_at) "
        "VALUES (?, NULL, ?, 'shared', ?)",
        (household_id, "Shared", now),
    )

    default_postal = get_default_postal() or None
    for username, password in entries:
        pw_hash = hash_password(password)
        user_cur = conn.execute(
            "INSERT INTO user (name, password_hash, household_id, postal_code) VALUES (?, ?, ?, ?)",
            (username, pw_hash, household_id, default_postal),
        )
        user_id = int(user_cur.lastrowid)
        conn.execute(
            "INSERT INTO list (household_id, owner_user_id, name, kind, created_at) "
            "VALUES (?, ?, ?, 'personal', ?)",
            (household_id, user_id, f"{username}'s List", now),
        )
