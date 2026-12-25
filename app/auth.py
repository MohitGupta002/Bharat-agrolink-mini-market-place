"""Admin authentication: scrypt hashing, server-side hashed sessions, and lockout."""

from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import os
from pathlib import Path
import secrets

from fastapi import Request, Response

from app.db import open_db

SESSION_COOKIE_NAME = "agrolink_session"
SESSION_IDLE_MINUTES = 30
MAX_FAILED_LOGINS = 5
LOCKOUT_MINUTES = 15
SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def hash_password(password: str, salt: bytes | None = None) -> str:
    """Hash a password with scrypt and a random 16-byte salt."""
    if salt is None:
        salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=32,
    )
    return f"{salt.hex()}:{derived.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a password against a stored salt:hash using constant-time comparison."""
    salt_hex, expected_hex = stored_hash.split(":", 1)
    actual_hex = hash_password(password, salt=bytes.fromhex(salt_hex)).split(":", 1)[1]
    return hmac.compare_digest(actual_hex, expected_hex)


def hash_session_token(raw_token: str) -> str:
    """Store only SHA-256 token digests in SQLite so DB reads cannot replay live sessions."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def create_session(db_path: Path | str, username: str) -> str:
    """Create a new random server-side session token and persist its digest."""
    raw_token = secrets.token_urlsafe(32)
    token_hash = hash_session_token(raw_token)
    now_iso = _utc_now().isoformat()
    with open_db(db_path) as conn:
        conn.execute(
            """
            INSERT INTO sessions (token_hash, username, created_at, last_seen_at)
            VALUES (?, ?, ?, ?)
            """,
            (token_hash, username, now_iso, now_iso),
        )
    return raw_token


def validate_session(
    db_path: Path | str,
    raw_token: str | None,
    idle_minutes: int = SESSION_IDLE_MINUTES,
) -> str | None:
    """Return username if token exists and is within idle timeout, otherwise None."""
    if not raw_token:
        return None
    token_hash = hash_session_token(raw_token)
    now = _utc_now()

    with open_db(db_path) as conn:
        row = conn.execute(
            "SELECT username, last_seen_at FROM sessions WHERE token_hash = ?",
            (token_hash,),
        ).fetchone()
        if row is None:
            return None

        last_seen = datetime.fromisoformat(row["last_seen_at"])
        if now - last_seen > timedelta(minutes=idle_minutes):
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
            return None

        conn.execute(
            "UPDATE sessions SET last_seen_at = ? WHERE token_hash = ?",
            (now.isoformat(), token_hash),
        )
        return row["username"]


def delete_session(db_path: Path | str, raw_token: str | None) -> None:
    """Delete a session row from the database (server-side logout)."""
    if not raw_token:
        return
    token_hash = hash_session_token(raw_token)
    with open_db(db_path) as conn:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))


def is_locked_out(db_path: Path | str, key: str) -> bool:
    """Return True if the login attempt key is currently within a lockout window."""
    now = _utc_now()
    with open_db(db_path) as conn:
        row = conn.execute(
            "SELECT locked_until FROM login_attempts WHERE key = ?",
            (key,),
        ).fetchone()
        if row is None or not row["locked_until"]:
            return False

        locked_until = datetime.fromisoformat(row["locked_until"])
        if now >= locked_until:
            conn.execute("DELETE FROM login_attempts WHERE key = ?", (key,))
            return False
        return True


def record_failed_login(
    db_path: Path | str,
    key: str,
    max_attempts: int = MAX_FAILED_LOGINS,
    lock_minutes: int = LOCKOUT_MINUTES,
) -> tuple[int, bool]:
    """Increment failure counter and lock out for lock_minutes upon hitting max_attempts."""
    with open_db(db_path) as conn:
        row = conn.execute(
            "SELECT failed_count FROM login_attempts WHERE key = ?",
            (key,),
        ).fetchone()
        failed_count = (row["failed_count"] if row else 0) + 1
        locked = failed_count >= max_attempts
        locked_until = (
            (_utc_now() + timedelta(minutes=lock_minutes)).isoformat()
            if locked
            else None
        )
        conn.execute(
            """
            INSERT INTO login_attempts (key, failed_count, locked_until)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                failed_count = excluded.failed_count,
                locked_until = excluded.locked_until
            """,
            (key, failed_count, locked_until),
        )
        return failed_count, locked


def clear_failed_logins(db_path: Path | str, key: str) -> None:
    """Reset failure counter after a successful login."""
    with open_db(db_path) as conn:
        conn.execute("DELETE FROM login_attempts WHERE key = ?", (key,))


def _cookie_is_secure(request: Request) -> bool:
    forwarded_proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return (
        request.url.scheme.lower() == "https"
        or forwarded_proto == "https"
        or os.environ.get("COOKIE_SECURE", "0") == "1"
    )


def set_session_cookie(response: Response, token: str, request: Request) -> None:
    """Set HttpOnly, SameSite=Strict session cookie (Secure when served over HTTPS)."""
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="strict",
        secure=_cookie_is_secure(request),
        path="/",
    )


def clear_session_cookie(response: Response, request: Request) -> None:
    """Expire the session cookie in the browser."""
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        httponly=True,
        samesite="strict",
        secure=_cookie_is_secure(request),
        path="/",
    )
