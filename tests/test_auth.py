"""Unit tests for password hashing and HMAC session signing."""

from __future__ import annotations

import pytest

from app import auth


def test_scrypt_hash_verify_roundtrip() -> None:
    hashed = auth.hash_password("correct-horse-battery")
    assert hashed.startswith("scrypt$")
    assert len(hashed.split("$")) == 3
    assert auth.verify_password("correct-horse-battery", hashed) is True
    assert auth.verify_password("wrong-password", hashed) is False


@pytest.mark.parametrize(
    "bad_hash",
    [
        "",
        "plain-text",
        "scrypt$onlytwo",
        "bcrypt$abcd$1234",
        "scrypt$not-hex$1234",
        "scrypt$abcd$not-hex",
        "scrypt$$1234",
        "scrypt$abcd$",
    ],
)
def test_verify_password_malformed_returns_false(bad_hash: str) -> None:
    assert auth.verify_password("anything", bad_hash) is False


def test_session_cookie_accept_and_reject() -> None:
    secret = "unit-test-secret"
    token = auth.sign_session(user_id=7, secret=secret, issued_at=1_700_000_000)
    assert auth.verify_session(token, secret=secret, now=1_700_000_100) == 7

    # Tampered signature
    parts = token.split(".")
    tampered = f"{parts[0]}.{parts[1]}.{'A' * len(parts[2])}"
    assert auth.verify_session(tampered, secret=secret, now=1_700_000_100) is None

    # Wrong secret
    assert auth.verify_session(token, secret="other-secret", now=1_700_000_100) is None

    # Expired token
    assert auth.verify_session(token, secret=secret, max_age=60, now=1_700_000_100) is None

    # Malformed token shapes
    assert auth.verify_session("not-a-token", secret=secret) is None
    assert auth.verify_session("0.1700000000.sig", secret=secret) is None
    assert auth.verify_session("abc.1700000000.sig", secret=secret) is None


def test_missing_secret_raises_naming_var(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DEALS_SECRET", raising=False)
    with pytest.raises(RuntimeError) as exc_info:
        auth.get_secret()
    assert "DEALS_SECRET" in str(exc_info.value)

    monkeypatch.setenv("DEALS_SECRET", "   ")
    with pytest.raises(RuntimeError) as exc_info_empty:
        auth.get_secret()
    assert "DEALS_SECRET" in str(exc_info_empty.value)
