"""Stdlib-only end-to-end smoke script against a running deals server."""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Return 3xx responses directly so HTTPCookieProcessor captures cookies."""

    def http_error_302(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
    ) -> Any:
        return fp

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


def _parse_env_users(raw_users: str) -> list[tuple[str, str]]:
    users: list[tuple[str, str]] = []
    for chunk in raw_users.split(","):
        item = chunk.strip()
        if not item or ":" not in item:
            continue
        name, password = item.split(":", 1)
        name = name.strip()
        if name and password:
            users.append((name, password))
    return users


def _build_opener() -> urllib.request.OpenerDirector:
    jar = http.cookiejar.CookieJar()
    return urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar),
        _NoRedirectHandler(),
    )


def _request(
    opener: urllib.request.OpenerDirector,
    method: str,
    url: str,
    *,
    form_data: dict[str, str] | None = None,
    json_data: dict[str, Any] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    data: bytes | None = None
    headers: dict[str, str] = {}
    if form_data is not None:
        data = urllib.parse.urlencode(form_data).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif json_data is not None:
        data = json.dumps(json_data).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with opener.open(req, timeout=35) as resp:
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            return int(resp.status), resp_headers, resp.read()
    except urllib.error.HTTPError as err:
        err_headers = {k.lower(): v for k, v in err.headers.items()} if err.headers else {}
        body = err.read() if err.fp is not None else b""
        return int(err.code), err_headers, body


def main() -> int:
    parser = argparse.ArgumentParser(description="Smoke test a running deals server.")
    parser.add_argument(
        "--base-url",
        default="http://127.0.0.1:8091",
        help="Base URL of the running deals server",
    )
    args = parser.parse_args()
    base = args.base_url.rstrip("/")

    raw_users = os.environ.get("DEALS_USERS", "").strip()
    postal = os.environ.get("DEALS_POSTAL", "").strip()
    if not raw_users or not postal:
        print(
            "Error: DEALS_USERS and DEALS_POSTAL environment variables must be set.",
            file=sys.stderr,
        )
        return 1

    users = _parse_env_users(raw_users)
    if len(users) < 2:
        print(
            "Error: DEALS_USERS must contain at least two 'name:password' entries.",
            file=sys.stderr,
        )
        return 1

    user1_name, user1_pass = users[0]
    user2_name, user2_pass = users[1]
    failures: list[str] = []

    def assert_that(cond: bool, msg: str) -> None:
        if not cond:
            failures.append(msg)

    opener1 = _build_opener()

    # 1. Login user 1
    status, _, _ = _request(
        opener1,
        "POST",
        f"{base}/login",
        form_data={"username": user1_name, "password": user1_pass},
    )
    print(f"POST /login ({user1_name}): {status}")
    assert_that(status in (200, 303), f"user1 login expected 200/303, got {status}")

    # 2. GET /
    status, _, _ = _request(opener1, "GET", f"{base}/")
    print(f"GET /: {status}")
    assert_that(status == 200, f"GET / expected 200, got {status}")

    # 3. GET /api/deals?q=milk
    status, resp_headers, body = _request(opener1, "GET", f"{base}/api/deals?q=milk")
    print(f"GET /api/deals?q=milk: {status}")
    assert_that(status == 200, f"GET /api/deals expected 200, got {status}")
    try:
        deals = json.loads(body.decode("utf-8")) if body else []
    except json.JSONDecodeError:
        deals = []
        assert_that(False, "GET /api/deals did not return valid JSON")
    is_degraded = resp_headers.get("x-deals-degraded", "").lower() == "true" or (
        isinstance(deals, list) and any(bool(row.get("degraded")) for row in deals)
    )
    if not is_degraded:
        assert_that(
            isinstance(deals, list) and len(deals) >= 1,
            "expected at least one deal when not degraded",
        )

    # 3b. GET /api/deals?q=olive oil (default unit-price-asc ordering)
    status, resp_headers, body = _request(opener1, "GET", f"{base}/api/deals?q=olive%20oil")
    print(f"GET /api/deals?q=olive%20oil: {status}")
    assert_that(status == 200, f"GET /api/deals?q=olive%20oil expected 200, got {status}")
    try:
        olive_deals = json.loads(body.decode("utf-8")) if body else []
    except json.JSONDecodeError:
        olive_deals = []
        assert_that(False, "GET /api/deals?q=olive%20oil did not return valid JSON")
    olive_degraded = resp_headers.get("x-deals-degraded", "").lower() == "true" or (
        isinstance(olive_deals, list) and any(bool(row.get("degraded")) for row in olive_deals)
    )
    if olive_degraded:
        print("Skipping olive oil unit-price ordering assertion: response is degraded.")
    elif isinstance(olive_deals, list):
        saw_null_unit = False
        unit_prices: list[float] = []
        for row in olive_deals:
            up = row.get("unit_price")
            if up is None:
                saw_null_unit = True
            else:
                assert_that(
                    not saw_null_unit,
                    "olive oil deals had non-null unit_price after a null unit_price",
                )
                unit_prices.append(float(up))
        assert_that(
            len(unit_prices) >= 1,
            "expected at least one olive oil deal with a non-null unit_price",
        )
        assert_that(
            unit_prices == sorted(unit_prices),
            f"olive oil unit_price values not non-decreasing: {unit_prices[:10]}",
        )

    # 4. Find shared list id
    status, _, body = _request(opener1, "GET", f"{base}/api/lists")
    print(f"GET /api/lists ({user1_name}): {status}")
    assert_that(status == 200, f"GET /api/lists expected 200, got {status}")
    lists_data = json.loads(body.decode("utf-8")) if status == 200 and body else []
    shared_lists = [lst for lst in lists_data if lst.get("kind") == "shared"]
    assert_that(bool(shared_lists), "no shared list found for household")
    shared_list_id = int(shared_lists[0]["id"]) if shared_lists else 1

    # 5. POST /api/list/items
    status, _, body = _request(
        opener1,
        "POST",
        f"{base}/api/list/items",
        json_data={"list_id": shared_list_id, "name": "smoke-test-milk", "qty": "1", "note": ""},
    )
    print(f"POST /api/list/items: {status}")
    assert_that(status == 201, f"POST /api/list/items expected 201, got {status}")
    created_item = json.loads(body.decode("utf-8")) if status == 201 and body else {}
    item_id = created_item.get("id")
    assert_that(item_id is not None, "POST /api/list/items missing item id")

    # 6. PATCH item checked=true
    if item_id is not None:
        status, _, _ = _request(
            opener1,
            "PATCH",
            f"{base}/api/list/items/{item_id}",
            json_data={"checked": True},
        )
        print(f"PATCH /api/list/items/{item_id}: {status}")
        assert_that(status == 200, f"PATCH /api/list/items expected 200, got {status}")

    # 7. GET /api/watchlist and POST/GET/DELETE unit-target staple
    status, _, _ = _request(opener1, "GET", f"{base}/api/watchlist")
    print(f"GET /api/watchlist: {status}")
    assert_that(status == 200, f"GET /api/watchlist expected 200, got {status}")

    status, _, body = _request(
        opener1,
        "POST",
        f"{base}/api/watchlist",
        json_data={
            "name": "olive oil",
            "target_price": 8.0,
            "target_unit_price": 12.0,
            "target_unit": "L",
        },
    )
    print(f"POST /api/watchlist: {status}")
    assert_that(status == 201, f"POST /api/watchlist expected 201, got {status}")
    created_staple = json.loads(body.decode("utf-8")) if status == 201 and body else {}
    staple_id = created_staple.get("id")
    assert_that(staple_id is not None, "POST /api/watchlist missing staple id")

    # 8. GET /api/watchlist/matches
    status, _, body = _request(opener1, "GET", f"{base}/api/watchlist/matches")
    print(f"GET /api/watchlist/matches: {status}")
    assert_that(status == 200, f"GET /api/watchlist/matches expected 200, got {status}")
    try:
        matches_data = json.loads(body.decode("utf-8")) if body else []
    except json.JSONDecodeError:
        matches_data = []
        assert_that(False, "GET /api/watchlist/matches did not return valid JSON")
    assert_that(isinstance(matches_data, list), "watchlist matches must be a JSON list")
    required_match_keys = {
        "name",
        "target_price",
        "target_unit_price",
        "target_unit",
        "best_by_unit",
        "best_by_price",
        "meets_target",
        "basis",
    }
    if isinstance(matches_data, list):
        for entry in matches_data:
            missing = required_match_keys - set(entry.keys())
            assert_that(not missing, f"watchlist match missing keys: {sorted(missing)}")
        if staple_id is not None:
            created_matches = [m for m in matches_data if m.get("id") == staple_id]
            assert_that(bool(created_matches), "created olive oil staple missing from matches")
            if created_matches:
                assert_that(
                    created_matches[0].get("basis") is not None,
                    "created olive oil staple expected non-null basis",
                )

    if staple_id is not None:
        status, _, _ = _request(opener1, "DELETE", f"{base}/api/watchlist/{staple_id}")
        print(f"DELETE /api/watchlist/{staple_id}: {status}")
        assert_that(status == 204, f"DELETE /api/watchlist expected 204, got {status}")

    # 9. GET /api/history?item=milk
    status, _, _ = _request(opener1, "GET", f"{base}/api/history?item=milk")
    print(f"GET /api/history?item=milk: {status}")
    assert_that(status == 200, f"GET /api/history expected 200, got {status}")

    # 10. Login user 2 and verify shared list contains added item
    opener2 = _build_opener()
    status, _, _ = _request(
        opener2,
        "POST",
        f"{base}/login",
        form_data={"username": user2_name, "password": user2_pass},
    )
    print(f"POST /login ({user2_name}): {status}")
    assert_that(status in (200, 303), f"user2 login expected 200/303, got {status}")

    status, _, body = _request(opener2, "GET", f"{base}/api/lists")
    print(f"GET /api/lists ({user2_name}): {status}")
    assert_that(status == 200, f"user2 GET /api/lists expected 200, got {status}")
    lists2 = json.loads(body.decode("utf-8")) if status == 200 and body else []
    shared2 = [lst for lst in lists2 if lst.get("kind") == "shared"]
    shared_items = shared2[0].get("items", []) if shared2 else []
    assert_that(
        item_id is not None and any(it.get("id") == item_id for it in shared_items),
        "user2 shared list does not contain item added by user1",
    )

    # 11. DELETE item
    if item_id is not None:
        status, _, _ = _request(opener2, "DELETE", f"{base}/api/list/items/{item_id}")
        print(f"DELETE /api/list/items/{item_id}: {status}")
        assert_that(status == 204, f"DELETE /api/list/items expected 204, got {status}")

    if failures:
        print("\nSmoke test failures:", file=sys.stderr)
        for msg in failures:
            print(f" - {msg}", file=sys.stderr)
        return 1

    print("\nAll smoke assertions passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
