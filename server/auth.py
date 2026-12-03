"""Password hashing and the signed-in user cookie. No extra dependencies."""

from __future__ import annotations

import hashlib
import os
import secrets
import uuid

from . import db

TOKEN_COOKIE = "workbench_token"
TOKEN_MAX_AGE = 60 * 60 * 24 * 30


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
    return f"{salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt_hex, digest_hex = stored.split("$", 1)
        salt = bytes.fromhex(salt_hex)
    except ValueError:
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000).hex()
    return secrets.compare_digest(digest, digest_hex)


def test_username() -> str:
    return os.environ.get("WORKBENCH_TEST_USER", "tester").strip() or "tester"


def test_password() -> str:
    return os.environ.get("WORKBENCH_TEST_PASSWORD", "tester123")


def seed_test_account(now: str) -> dict:
    """Create the built-in account once, and keep earlier single-user sessions under it."""
    username = test_username()
    existing = db.user_by_username(username)
    created = existing is None
    if existing is None:
        user_id = uuid.uuid4().hex
        db.create_user(user_id, username, hash_password(test_password()), now)
    else:
        user_id = existing["id"]
    db.claim_unowned(user_id)
    return {"id": user_id, "username": username, "created": created}
