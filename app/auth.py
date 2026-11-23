"""Password hashing and HMAC-signed session cookies."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import time

SESSION_COOKIE_NAME = "deals_session"
SESSION_MAX_AGE_SECONDS = 30 * 24 * 60 * 60

_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1
_SALT_BYTES = 16
_MAX_FUTURE_SKEW_SECONDS = 300


def get_secret() -> str:
    """Return the non-empty DEALS_SECRET or raise RuntimeError."""
    secret = os.environ.get("DEALS_SECRET", "")
    if not secret.strip():
        raise RuntimeError("DEALS_SECRET environment variable must be set and non-empty")
    return secret


def hash_password(password: str) -> str:
    """Hash a password using scrypt with a random 16-byte per-user salt."""
    salt = secrets.token_bytes(_SALT_BYTES)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
    )
    return f"scrypt${salt.hex()}${derived.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a password against a stored scrypt$salt$hash string."""
    if not isinstance(stored_hash, str):
        return False
    parts = stored_hash.split("$")
    if len(parts) != 3 or parts[0] != "scrypt":
        return False
    _, salt_hex, hash_hex = parts
    if not salt_hex or not hash_hex:
        return False
    try:
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
    except ValueError:
        return False
    if not salt or not expected:
        return False
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=len(expected),
    )
    return hmac.compare_digest(derived, expected)


def _compute_sig(payload: str, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def sign_session(
    user_id: int,
    secret: str | None = None,
    issued_at: int | None = None,
) -> str:
    """Create a signed '<user_id>.<issued_at>.<sig>' session cookie value."""
    key = secret if secret is not None else get_secret()
    if not key.strip():
        raise RuntimeError("DEALS_SECRET environment variable must be set and non-empty")
    ts = int(time.time()) if issued_at is None else int(issued_at)
    payload = f"{int(user_id)}.{ts}"
    sig = _compute_sig(payload, key)
    return f"{payload}.{sig}"


def verify_session(
    token: str,
    secret: str | None = None,
    max_age: int = SESSION_MAX_AGE_SECONDS,
    now: int | None = None,
) -> int | None:
    """Verify a signed session token and return user_id if valid, else None."""
    if not isinstance(token, str) or not token:
        return None
    parts = token.split(".")
    if len(parts) != 3:
        return None
    user_id_str, issued_str, sig = parts
    if not user_id_str or not issued_str or not sig:
        return None
    try:
        user_id = int(user_id_str)
        issued_at = int(issued_str)
    except ValueError:
        return None
    if user_id <= 0:
        return None

    key = secret if secret is not None else get_secret()
    if not key.strip():
        return None

    expected_sig = _compute_sig(f"{user_id}.{issued_at}", key)
    if not hmac.compare_digest(sig, expected_sig):
        return None

    current = int(time.time()) if now is None else int(now)
    age = current - issued_at
    if age < -_MAX_FUTURE_SKEW_SECONDS or age > max_age:
        return None
    return user_id
