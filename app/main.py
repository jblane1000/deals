"""FastAPI application and all HTTP routes for the deals household shopping app."""

from __future__ import annotations

import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Form, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from app import auth, db, flipp

BASE_DIR = Path(__file__).resolve().parent.parent
LIST_LOOKUP_CAP = 25
MIN_PASSWORD_LENGTH = 8


class ListItemCreate(BaseModel):
    """Payload for adding an item to a shopping list."""

    list_id: int
    name: str = Field(min_length=1)
    qty: str = ""
    note: str = ""


class ListItemPatch(BaseModel):
    """Payload for updating a shopping list item."""

    checked: bool | None = None
    name: str | None = None
    note: str | None = None
    qty: str | None = None


class WatchlistCreate(BaseModel):
    """Payload for adding a staple to the household watchlist."""

    name: str = Field(min_length=1)
    target_price: float | None = Field(default=None, ge=0)
    target_unit_price: float | None = Field(default=None, ge=0)
    target_unit: str | None = None


class PostalUpdate(BaseModel):
    """Payload for updating a user's postal code override."""

    postal_code: str = Field(min_length=1)


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    """Validate secret, initialize SQLite schema, and seed users on first boot."""
    auth.get_secret()
    db.init_db()
    with db.db_session() as conn:
        db.seed_users_if_empty(conn)
    yield


app = FastAPI(title="Deals", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


def _get_session_user(request: Request, conn: sqlite3.Connection) -> dict[str, Any] | None:
    token = request.cookies.get(auth.SESSION_COOKIE_NAME)
    if not token:
        return None
    user_id = auth.verify_session(token)
    if user_id is None:
        return None
    row = conn.execute(
        "SELECT u.id, u.name, u.household_id, u.postal_code, h.name AS household_name "
        "FROM user u JOIN household h ON h.id = u.household_id WHERE u.id = ?",
        (user_id,),
    ).fetchone()
    return dict(row) if row is not None else None


def _require_page_user(
    request: Request, conn: sqlite3.Connection
) -> dict[str, Any] | RedirectResponse:
    user = _get_session_user(request, conn)
    if user is None:
        return RedirectResponse(url="/login", status_code=303)
    return user


def _require_api_user(request: Request, conn: sqlite3.Connection) -> dict[str, Any]:
    user = _get_session_user(request, conn)
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    return user


def _effective_postal(user: dict[str, Any]) -> str:
    return flipp.normalize_postal(user.get("postal_code")) or db.get_default_postal()


def _accessible_lists(conn: sqlite3.Connection, user: dict[str, Any]) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, household_id, owner_user_id, name, kind, created_at "
        "FROM list WHERE household_id = ? AND (kind = 'shared' OR owner_user_id = ?) "
        "ORDER BY CASE WHEN kind = 'shared' THEN 0 ELSE 1 END, id ASC",
        (user["household_id"], user["id"]),
    ).fetchall()
    return [dict(row) for row in rows]


def _serialize_list_item(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "list_id": int(row["list_id"]),
        "name": row["name"],
        "qty": row["qty"],
        "note": row["note"],
        "checked": bool(row["checked"]),
        "created_at": row["created_at"],
    }


def _cheapest_deal_for_item(
    conn: sqlite3.Connection,
    name: str,
    postal: str,
) -> dict[str, Any] | None:
    if not postal or not flipp.is_safe_query(name):
        return None
    try:
        result = flipp.cached_search(conn, name, postal, "price-asc")
    except Exception:
        return None
    candidates = [item for item in result.items if item.get("price") is not None]
    if not candidates:
        return None
    best = min(candidates, key=lambda item: float(item["price"]))
    return {
        "price": best["price"],
        "merchant": best.get("merchant"),
        "valid_to": best.get("valid_to"),
        "degraded": result.degraded,
    }


@app.get("/healthz")
def healthz() -> dict[str, bool]:
    """Liveness check that touches neither flipp nor SQLite."""
    return {"ok": True}


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request) -> Response:
    """Render login page or redirect authenticated users to /."""
    with db.db_session() as conn:
        if _get_session_user(request, conn) is not None:
            return RedirectResponse(url="/", status_code=303)
    return templates.TemplateResponse(
        request,
        "login.html",
        {"error": None, "username": ""},
    )


@app.post("/login", response_class=HTMLResponse)
def login_submit(
    request: Request,
    username: str = Form(""),
    password: str = Form(""),
) -> Response:
    """Verify credentials and issue an HMAC-signed session cookie."""
    clean_user = username.strip()
    with db.db_session() as conn:
        row = conn.execute(
            "SELECT id, password_hash FROM user WHERE name = ?",
            (clean_user,),
        ).fetchone()

    if row is None or not auth.verify_password(password, row["password_hash"]):
        return templates.TemplateResponse(
            request,
            "login.html",
            {"error": "Invalid username or password.", "username": clean_user},
            status_code=401,
        )

    token = auth.sign_session(int(row["id"]))
    response = RedirectResponse(url="/", status_code=303)
    response.set_cookie(
        key=auth.SESSION_COOKIE_NAME,
        value=token,
        max_age=auth.SESSION_MAX_AGE_SECONDS,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return response


@app.get("/logout")
def logout() -> RedirectResponse:
    """Clear the session cookie and redirect to /login."""
    response = RedirectResponse(url="/login", status_code=303)
    response.delete_cookie(key=auth.SESSION_COOKIE_NAME, path="/")
    return response


def _render_account_page(
    request: Request,
    user: dict[str, Any] | None,
    *,
    error: str | None = None,
    changed: bool = False,
    status_code: int = 200,
) -> Response:
    return templates.TemplateResponse(
        request,
        "account.html",
        {
            "user": user,
            "postal": _effective_postal(user) if user is not None else "",
            "active_nav": "account",
            "error": error,
            "changed": changed,
            "min_length": MIN_PASSWORD_LENGTH,
        },
        status_code=status_code,
    )


@app.get("/account/password", response_class=HTMLResponse)
def account_password_page(request: Request, changed: str = "") -> Response:
    """Render the authenticated change-password screen."""
    with db.db_session() as conn:
        user_or_redir = _require_page_user(request, conn)
        if isinstance(user_or_redir, RedirectResponse):
            return user_or_redir
        user = user_or_redir

    return _render_account_page(request, user, changed=(changed == "1"))


@app.post("/account/password", response_class=HTMLResponse)
def change_password_submit(
    request: Request,
    current_password: str = Form(""),
    new_password: str = Form(""),
    confirm_password: str = Form(""),
) -> Response:
    """Validate current password and update the logged-in user's password hash."""
    with db.db_session() as conn:
        user = _get_session_user(request, conn)
        if user is None:
            return _render_account_page(
                request,
                None,
                error="Authentication is required to change your password.",
                status_code=401,
            )

        row = conn.execute(
            "SELECT password_hash FROM user WHERE id = ?",
            (user["id"],),
        ).fetchone()
        if row is None or not auth.verify_password(current_password, row["password_hash"]):
            return _render_account_page(
                request,
                user,
                error="Current password is incorrect.",
                status_code=403,
            )

        if len(new_password) < MIN_PASSWORD_LENGTH:
            return _render_account_page(
                request,
                user,
                error=f"New password must be at least {MIN_PASSWORD_LENGTH} characters long.",
                status_code=400,
            )

        if confirm_password != new_password:
            return _render_account_page(
                request,
                user,
                error="New password and confirmation do not match.",
                status_code=400,
            )

        new_hash = auth.hash_password(new_password)
        conn.execute(
            "UPDATE user SET password_hash = ? WHERE id = ?",
            (new_hash, user["id"]),
        )

    return RedirectResponse(url="/account/password?changed=1", status_code=303)


@app.get("/", response_class=HTMLResponse)
def search_page(request: Request, q: str = "", sort: str = flipp.DEFAULT_SORT) -> Response:
    """Render the deals search page."""
    with db.db_session() as conn:
        user_or_redir = _require_page_user(request, conn)
        if isinstance(user_or_redir, RedirectResponse):
            return user_or_redir
        user = user_or_redir
        lists = _accessible_lists(conn, user)

    return templates.TemplateResponse(
        request,
        "search.html",
        {
            "user": user,
            "postal": _effective_postal(user),
            "lists": lists,
            "initial_q": q,
            "initial_sort": flipp.normalize_sort(sort),
            "active_nav": "search",
        },
    )


@app.get("/api/deals")
def api_deals(request: Request, q: str = "", sort: str = flipp.DEFAULT_SORT) -> JSONResponse:
    """Search deals via cached flipp wrapper and record flyer prices in price_history."""
    with db.db_session() as conn:
        user = _require_api_user(request, conn)
        clean_q = q.strip()
        if not clean_q:
            return JSONResponse([])
        if clean_q.startswith("-"):
            raise HTTPException(status_code=400, detail="Query must not start with '-'")

        postal = _effective_postal(user)
        clean_sort = flipp.normalize_sort(sort)
        result = flipp.cached_search(conn, clean_q, postal, clean_sort)

        if result.degraded and not result.stale and not result.items:
            return JSONResponse(
                status_code=503,
                content={
                    "code": "deals_source_unavailable",
                    "error": result.error or "flipp fetch failed with no cached payload",
                },
                headers={
                    "X-Deals-Degraded": "true",
                    "X-Deals-Stale": "false",
                },
            )

        if not result.degraded and result.items:
            flipp.record_price_history(conn, result.items)

        ordered_items = flipp.sort_items(result.items, clean_sort)
        payload = [
            {
                "name": item.get("name", ""),
                "price": item.get("price"),
                "was": item.get("was"),
                "discount_pct": item.get("discount_pct"),
                "merchant": item.get("merchant"),
                "type": item.get("type"),
                "valid_to": item.get("valid_to"),
                "unit_price": item.get("unit_price"),
                "unit": item.get("unit"),
                "category": item.get("category"),
                "sale_story": item.get("sale_story"),
                "degraded": result.degraded,
            }
            for item in ordered_items
        ]
        return JSONResponse(
            content=payload,
            headers={
                "X-Deals-Degraded": "true" if result.degraded else "false",
                "X-Deals-Stale": "true" if result.stale else "false",
            },
        )


@app.get("/list", response_class=HTMLResponse)
def list_page(request: Request) -> Response:
    """Render shared and personal shopping lists with cheapest current deal annotations."""
    with db.db_session() as conn:
        user_or_redir = _require_page_user(request, conn)
        if isinstance(user_or_redir, RedirectResponse):
            return user_or_redir
        user = user_or_redir
        postal = _effective_postal(user)
        lists = _accessible_lists(conn, user)

        lookups_used = 0
        for lst in lists:
            rows = conn.execute(
                "SELECT id, list_id, name, qty, note, checked, created_at "
                "FROM list_item WHERE list_id = ? ORDER BY created_at ASC, id ASC",
                (lst["id"],),
            ).fetchall()
            items: list[dict[str, Any]] = []
            for row in rows:
                item = _serialize_list_item(row)
                if lookups_used < LIST_LOOKUP_CAP:
                    item["deal"] = _cheapest_deal_for_item(conn, item["name"], postal)
                    lookups_used += 1
                else:
                    item["deal"] = None
                items.append(item)
            lst["items"] = items

    return templates.TemplateResponse(
        request,
        "list.html",
        {
            "user": user,
            "postal": postal,
            "lists": lists,
            "active_nav": "list",
        },
    )


@app.get("/api/lists")
def api_lists(request: Request) -> list[dict[str, Any]]:
    """Return shared and personal lists with their items for the current user."""
    with db.db_session() as conn:
        user = _require_api_user(request, conn)
        lists = _accessible_lists(conn, user)
        for lst in lists:
            rows = conn.execute(
                "SELECT id, list_id, name, qty, note, checked, created_at "
                "FROM list_item WHERE list_id = ? ORDER BY created_at ASC, id ASC",
                (lst["id"],),
            ).fetchall()
            lst["items"] = [_serialize_list_item(row) for row in rows]
        return lists


@app.post("/api/list/items", status_code=201)
def api_add_list_item(request: Request, body: ListItemCreate) -> dict[str, Any]:
    """Add an item to a shared or personal list belonging to the user's household."""
    clean_name = body.name.strip()
    if not clean_name:
        raise HTTPException(status_code=422, detail="Item name must not be empty")

    with db.db_session() as conn:
        user = _require_api_user(request, conn)
        target_list = conn.execute(
            "SELECT id, household_id, owner_user_id, kind FROM list WHERE id = ?",
            (body.list_id,),
        ).fetchone()
        if target_list is None or target_list["household_id"] != user["household_id"]:
            raise HTTPException(status_code=404, detail="List not found")
        if target_list["kind"] == "personal" and target_list["owner_user_id"] != user["id"]:
            raise HTTPException(status_code=403, detail="Cannot edit another user's personal list")

        now = db.utc_now_iso()
        cur = conn.execute(
            "INSERT INTO list_item (list_id, name, qty, note, checked, created_at) "
            "VALUES (?, ?, ?, ?, 0, ?)",
            (body.list_id, clean_name, body.qty.strip(), body.note.strip(), now),
        )
        row = conn.execute(
            "SELECT id, list_id, name, qty, note, checked, created_at FROM list_item WHERE id = ?",
            (int(cur.lastrowid),),
        ).fetchone()
        assert row is not None
        return _serialize_list_item(row)


def _get_accessible_list_item(
    conn: sqlite3.Connection, item_id: int, user: dict[str, Any]
) -> sqlite3.Row:
    row = conn.execute(
        "SELECT li.id, li.list_id, li.name, li.qty, li.note, li.checked, li.created_at, "
        "l.household_id, l.owner_user_id, l.kind "
        "FROM list_item li JOIN list l ON l.id = li.list_id WHERE li.id = ?",
        (item_id,),
    ).fetchone()
    if row is None or row["household_id"] != user["household_id"]:
        raise HTTPException(status_code=404, detail="List item not found")
    if row["kind"] == "personal" and row["owner_user_id"] != user["id"]:
        raise HTTPException(status_code=403, detail="Cannot edit another user's personal list")
    return row


@app.patch("/api/list/items/{item_id}")
def api_patch_list_item(request: Request, item_id: int, body: ListItemPatch) -> dict[str, Any]:
    """Update checked state, name, qty, or note of a list item."""
    with db.db_session() as conn:
        user = _require_api_user(request, conn)
        existing = _get_accessible_list_item(conn, item_id, user)

        new_name = existing["name"]
        if body.name is not None:
            stripped = body.name.strip()
            if not stripped:
                raise HTTPException(status_code=422, detail="Item name must not be empty")
            new_name = stripped

        new_qty = existing["qty"] if body.qty is None else body.qty.strip()
        new_note = existing["note"] if body.note is None else body.note.strip()
        new_checked = int(bool(existing["checked"])) if body.checked is None else int(body.checked)

        conn.execute(
            "UPDATE list_item SET name = ?, qty = ?, note = ?, checked = ? WHERE id = ?",
            (new_name, new_qty, new_note, new_checked, item_id),
        )
        updated = conn.execute(
            "SELECT id, list_id, name, qty, note, checked, created_at FROM list_item WHERE id = ?",
            (item_id,),
        ).fetchone()
        assert updated is not None
        return _serialize_list_item(updated)


@app.delete("/api/list/items/{item_id}", status_code=204)
def api_delete_list_item(request: Request, item_id: int) -> Response:
    """Delete an item from an accessible shopping list."""
    with db.db_session() as conn:
        user = _require_api_user(request, conn)
        _get_accessible_list_item(conn, item_id, user)
        conn.execute("DELETE FROM list_item WHERE id = ?", (item_id,))
    return Response(status_code=204)


@app.get("/watchlist", response_class=HTMLResponse)
def watchlist_page(request: Request) -> Response:
    """Render the household staples watchlist page."""
    with db.db_session() as conn:
        user_or_redir = _require_page_user(request, conn)
        if isinstance(user_or_redir, RedirectResponse):
            return user_or_redir
        user = user_or_redir
        rows = conn.execute(
            "SELECT id, name, target_price, target_unit_price, target_unit, created_at "
            "FROM watchlist WHERE household_id = ? ORDER BY created_at ASC, id ASC",
            (user["household_id"],),
        ).fetchall()
        staples = [dict(row) for row in rows]

    return templates.TemplateResponse(
        request,
        "watchlist.html",
        {
            "user": user,
            "postal": _effective_postal(user),
            "staples": staples,
            "active_nav": "watchlist",
        },
    )


@app.get("/api/watchlist")
def api_get_watchlist(request: Request) -> list[dict[str, Any]]:
    """Return all staples in the household watchlist."""
    with db.db_session() as conn:
        user = _require_api_user(request, conn)
        rows = conn.execute(
            "SELECT id, name, target_price, target_unit_price, target_unit, created_at "
            "FROM watchlist WHERE household_id = ? ORDER BY created_at ASC, id ASC",
            (user["household_id"],),
        ).fetchall()
        return [dict(row) for row in rows]


@app.post("/api/watchlist", status_code=201)
def api_add_watchlist(request: Request, body: WatchlistCreate) -> dict[str, Any]:
    """Add a staple with target price and optional unit target to the household watchlist."""
    clean_name = body.name.strip()
    if not clean_name:
        raise HTTPException(status_code=422, detail="Staple name must not be empty")
    if body.target_price is None and body.target_unit_price is None:
        raise HTTPException(
            status_code=422,
            detail="Provide target_price, target_unit_price, or both",
        )

    clean_unit = body.target_unit.strip() if body.target_unit is not None else None
    if not clean_unit:
        clean_unit = None
    unit_price = float(body.target_unit_price) if body.target_unit_price is not None else None

    with db.db_session() as conn:
        user = _require_api_user(request, conn)
        now = db.utc_now_iso()
        cur = conn.execute(
            "INSERT INTO watchlist "
            "(household_id, name, target_price, target_unit_price, target_unit, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                user["household_id"],
                clean_name,
                float(body.target_price) if body.target_price is not None else None,
                unit_price,
                clean_unit,
                now,
            ),
        )
        row = conn.execute(
            "SELECT id, name, target_price, target_unit_price, target_unit, created_at "
            "FROM watchlist WHERE id = ?",
            (int(cur.lastrowid),),
        ).fetchone()
        assert row is not None
        return dict(row)


@app.delete("/api/watchlist/{item_id}", status_code=204)
def api_delete_watchlist(request: Request, item_id: int) -> Response:
    """Remove a staple from the household watchlist."""
    with db.db_session() as conn:
        user = _require_api_user(request, conn)
        row = conn.execute(
            "SELECT id, household_id FROM watchlist WHERE id = ?",
            (item_id,),
        ).fetchone()
        if row is None or row["household_id"] != user["household_id"]:
            raise HTTPException(status_code=404, detail="Watchlist item not found")
        conn.execute("DELETE FROM watchlist WHERE id = ?", (item_id,))
    return Response(status_code=204)


def _format_best_deal(item: dict[str, Any] | None) -> dict[str, Any] | None:
    if item is None:
        return None
    return {
        "merchant": item.get("merchant"),
        "price": item.get("price"),
        "unit_price": item.get("unit_price"),
        "unit": item.get("unit"),
        "valid_to": item.get("valid_to"),
    }


def _evaluate_watchlist_match(
    *,
    target_price: float | None,
    target_unit_price: float | None,
    target_unit: str | None,
    best_by_unit: dict[str, Any] | None,
    best_by_price: dict[str, Any] | None,
) -> tuple[bool | None, str | None]:
    """Compare deals against per-unit target first (literal unit match), else absolute price."""
    if target_unit_price is not None and best_by_unit is not None:
        best_unit_raw = best_by_unit.get("unit")
        best_unit = best_unit_raw.strip() if isinstance(best_unit_raw, str) else None
        unit_matches = target_unit is None or (
            best_unit is not None and best_unit.lower() == target_unit.lower()
        )
        if unit_matches:
            return float(best_by_unit["unit_price"]) <= target_unit_price, "unit_price"

    if target_price is not None:
        meets = best_by_price is not None and float(best_by_price["price"]) <= target_price
        return meets, "price_absolute"

    return None, None


@app.get("/api/watchlist/matches")
def api_watchlist_matches(request: Request) -> list[dict[str, Any]]:
    """Evaluate each watchlist staple against current cached deals."""
    with db.db_session() as conn:
        user = _require_api_user(request, conn)
        postal = _effective_postal(user)
        staples = conn.execute(
            "SELECT id, name, target_price, target_unit_price, target_unit FROM watchlist "
            "WHERE household_id = ? ORDER BY created_at ASC, id ASC",
            (user["household_id"],),
        ).fetchall()

        matches: list[dict[str, Any]] = []
        for staple in staples:
            result = flipp.cached_search(conn, staple["name"], postal, "unit-price-asc")
            by_unit_sorted = flipp.sort_items(result.items, "unit-price-asc")
            by_price_sorted = flipp.sort_items(result.items, "price-asc")

            best_unit_item = next(
                (item for item in by_unit_sorted if item.get("unit_price") is not None),
                None,
            )
            best_price_item = next(
                (item for item in by_price_sorted if item.get("price") is not None),
                None,
            )

            best_by_unit = _format_best_deal(best_unit_item)
            best_by_price = _format_best_deal(best_price_item)

            target_price = (
                float(staple["target_price"]) if staple["target_price"] is not None else None
            )
            target_unit_price = (
                float(staple["target_unit_price"])
                if staple["target_unit_price"] is not None
                else None
            )
            raw_unit = staple["target_unit"]
            target_unit = (
                raw_unit.strip() if isinstance(raw_unit, str) and raw_unit.strip() else None
            )

            meets_target, basis = _evaluate_watchlist_match(
                target_price=target_price,
                target_unit_price=target_unit_price,
                target_unit=target_unit,
                best_by_unit=best_by_unit,
                best_by_price=best_by_price,
            )

            entry: dict[str, Any] = {
                "id": int(staple["id"]),
                "name": staple["name"],
                "target_price": target_price,
                "target_unit_price": target_unit_price,
                "target_unit": target_unit,
                "best_by_unit": best_by_unit,
                "best_by_price": best_by_price,
                "meets_target": meets_target,
                "basis": basis,
            }
            if result.degraded:
                entry["degraded"] = True
            matches.append(entry)
        return matches


@app.get("/api/history")
def api_history(request: Request, item: str = "") -> list[dict[str, Any]]:
    """Return observed flyer price history matching the item query."""
    with db.db_session() as conn:
        _require_api_user(request, conn)
        clean_item = item.strip()
        if not clean_item:
            return []
        rows = conn.execute(
            "SELECT item_name, merchant, price, unit, observed_at, valid_to "
            "FROM price_history "
            "WHERE LOWER(item_name) LIKE '%' || LOWER(?) || '%' "
            "ORDER BY observed_at DESC, id DESC LIMIT 200",
            (clean_item,),
        ).fetchall()
        return [
            {
                "item_name": row["item_name"],
                "merchant": row["merchant"],
                "price": row["price"],
                "unit": row["unit"],
                "observed_at": row["observed_at"],
                "valid_to": row["valid_to"] or None,
            }
            for row in rows
        ]


@app.post("/api/user/postal")
def api_update_postal(request: Request, body: PostalUpdate) -> dict[str, str]:
    """Validate and update the current user's postal code override."""
    normalized = flipp.normalize_postal(body.postal_code)
    if not flipp.is_valid_postal(normalized):
        raise HTTPException(status_code=422, detail="Invalid postal/ZIP code format")

    with db.db_session() as conn:
        user = _require_api_user(request, conn)
        conn.execute(
            "UPDATE user SET postal_code = ? WHERE id = ?",
            (normalized, user["id"]),
        )
    return {"postal_code": normalized}
