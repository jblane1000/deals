"""Tests for the authenticated change-password screen and routes."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app import auth, db
from tests.conftest import login_as


def _user_hashes() -> dict[str, tuple[int, str]]:
    with db.db_session() as conn:
        rows = conn.execute("SELECT id, name, password_hash FROM user").fetchall()
    return {str(row["name"]): (int(row["id"]), str(row["password_hash"])) for row in rows}


def test_unauthenticated_get_redirects_to_login(client: TestClient) -> None:
    resp = client.get("/account/password", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/login"


def test_authenticated_page_and_topbar_link(client: TestClient) -> None:
    login_as(client, "jason", "pass1234")

    home = client.get("/")
    assert home.status_code == 200
    assert 'href="/account/password"' in home.text

    page = client.get("/account/password")
    assert page.status_code == 200
    assert 'action="/account/password"' in page.text
    assert 'name="current_password"' in page.text
    assert 'name="new_password"' in page.text
    assert 'name="confirm_password"' in page.text
    assert 'autocomplete="current-password"' in page.text
    assert page.text.count('autocomplete="new-password"') == 2
    assert "at least 8 characters" in page.text


def test_unauthenticated_post_returns_401_without_redirect(client: TestClient) -> None:
    # Touch home once or let TestClient lifespan initialize DB; verify initial hashes exist.
    before = _user_hashes()

    resp = client.post(
        "/account/password",
        data={
            "current_password": "secret-current-pw",
            "new_password": "secret-new-password",
            "confirm_password": "secret-new-password",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 401
    assert "Authentication is required" in resp.text
    assert "secret-current-pw" not in resp.text
    assert "secret-new-password" not in resp.text

    empty_resp = client.post("/account/password", data={}, follow_redirects=False)
    assert empty_resp.status_code == 401
    assert "Authentication is required" in empty_resp.text

    assert _user_hashes() == before


def test_happy_path_updates_only_current_user_and_keeps_session(client: TestClient) -> None:
    login_as(client, "jason", "pass1234")
    before = _user_hashes()
    _, old_jason_hash = before["jason"]
    _, old_zhanna_hash = before["zhanna"]

    resp = client.post(
        "/account/password",
        data={
            "current_password": "pass1234",
            "new_password": "new-secret-pw!",
            "confirm_password": "new-secret-pw!",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert resp.headers["location"] == "/account/password?changed=1"

    follow = client.get(resp.headers["location"])
    assert follow.status_code == 200
    assert "Your password has been updated" in follow.text
    assert "pass1234" not in follow.text
    assert "new-secret-pw!" not in follow.text
    assert "scrypt$" not in follow.text

    # Existing session cookie stays valid
    assert client.get("/").status_code == 200

    # DB hash updated for jason, untouched for zhanna
    after = _user_hashes()
    _, new_jason_hash = after["jason"]
    _, new_zhanna_hash = after["zhanna"]
    assert new_jason_hash != old_jason_hash
    assert auth.verify_password("new-secret-pw!", new_jason_hash)
    assert not auth.verify_password("pass1234", new_jason_hash)
    assert new_zhanna_hash == old_zhanna_hash
    assert auth.verify_password("pass5678", new_zhanna_hash)

    # Logout, verify old password fails 401 and new password works
    logout_resp = client.get("/logout", follow_redirects=False)
    assert logout_resp.status_code == 303

    old_login = client.post(
        "/login",
        data={"username": "jason", "password": "pass1234"},
        follow_redirects=False,
    )
    assert old_login.status_code == 401

    login_as(client, "jason", "new-secret-pw!")


def test_wrong_current_password_returns_403_and_leaves_hash_unchanged(client: TestClient) -> None:
    login_as(client, "jason", "pass1234")
    before = _user_hashes()

    resp = client.post(
        "/account/password",
        data={
            "current_password": "wrong-current-pw",
            "new_password": "valid-new-pw",
            "confirm_password": "valid-new-pw",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 403
    assert "Current password is incorrect" in resp.text
    assert "wrong-current-pw" not in resp.text
    assert "valid-new-pw" not in resp.text

    after = _user_hashes()
    assert after == before
    assert auth.verify_password("pass1234", after["jason"][1])


def test_confirmation_mismatch_returns_400_and_leaves_hash_unchanged(client: TestClient) -> None:
    login_as(client, "jason", "pass1234")
    before = _user_hashes()

    resp = client.post(
        "/account/password",
        data={
            "current_password": "pass1234",
            "new_password": "valid-new-pw-1",
            "confirm_password": "valid-new-pw-2",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 400
    assert "do not match" in resp.text
    assert "pass1234" not in resp.text
    assert "valid-new-pw-1" not in resp.text
    assert "valid-new-pw-2" not in resp.text

    after = _user_hashes()
    assert after == before
    assert auth.verify_password("pass1234", after["jason"][1])


def test_minimum_length_enforced_7_rejected_8_accepted(client: TestClient) -> None:
    login_as(client, "jason", "pass1234")
    before = _user_hashes()

    too_short = client.post(
        "/account/password",
        data={
            "current_password": "pass1234",
            "new_password": "seven77",
            "confirm_password": "seven77",
        },
        follow_redirects=False,
    )
    assert too_short.status_code == 400
    assert "at least 8 characters" in too_short.text
    assert "seven77" not in too_short.text
    assert "pass1234" not in too_short.text
    assert _user_hashes() == before

    exact_min = client.post(
        "/account/password",
        data={
            "current_password": "pass1234",
            "new_password": "eight888",
            "confirm_password": "eight888",
        },
        follow_redirects=False,
    )
    assert exact_min.status_code == 303
    assert exact_min.headers["location"] == "/account/password?changed=1"

    after = _user_hashes()
    assert after["jason"][1] != before["jason"][1]
    assert auth.verify_password("eight888", after["jason"][1])


def test_extra_user_fields_in_form_cannot_target_another_user(client: TestClient) -> None:
    login_as(client, "jason", "pass1234")
    before = _user_hashes()
    zhanna_id, old_zhanna_hash = before["zhanna"]
    _, old_jason_hash = before["jason"]

    # Attempting to pass zhanna's id/username alongside zhanna's password fails 403
    wrong_auth = client.post(
        "/account/password",
        data={
            "user_id": str(zhanna_id),
            "id": str(zhanna_id),
            "username": "zhanna",
            "name": "zhanna",
            "current_password": "pass5678",
            "new_password": "hijacked-pw",
            "confirm_password": "hijacked-pw",
        },
        follow_redirects=False,
    )
    assert wrong_auth.status_code == 403
    assert _user_hashes() == before

    # Even with jason's valid current password, extra fields targeting zhanna only update jason
    with_own_pw = client.post(
        "/account/password",
        data={
            "user_id": str(zhanna_id),
            "id": str(zhanna_id),
            "username": "zhanna",
            "name": "zhanna",
            "current_password": "pass1234",
            "new_password": "jason-only-pw",
            "confirm_password": "jason-only-pw",
        },
        follow_redirects=False,
    )
    assert with_own_pw.status_code == 303

    after = _user_hashes()
    assert after["zhanna"][1] == old_zhanna_hash
    assert auth.verify_password("pass5678", after["zhanna"][1])
    assert after["jason"][1] != old_jason_hash
    assert auth.verify_password("jason-only-pw", after["jason"][1])
