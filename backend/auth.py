"""
API-key authentication for the session routes.

Design notes:

- Keys are stored as a SHA-256 hash, never in plaintext. The full key is
  shown exactly once, when it's minted; losing it means minting a new one.
- SHA-256 (not bcrypt/argon2) is the right choice *here* specifically
  because the key is 32 bytes of `secrets` entropy, not a human-chosen
  password. There's no dictionary to attack, so a slow KDF would only cost
  latency on every request. Do NOT copy this pattern for user passwords.
- Lookup is a single indexed query on the hash, so auth doesn't get slower
  as the key table grows.
"""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timezone

from fastapi import Depends, HTTPException, Security
from fastapi.security import APIKeyHeader
from sqlalchemy.orm import Session as DBSession

from .config import settings
from .database import get_db
from .models import ApiKey

KEY_PREFIX = "sr_"
_PREFIX_DISPLAY_LEN = 11  # "sr_" + first 8 chars of the secret

# auto_error=False so a missing header produces our own 401 with a useful
# message rather than FastAPI's bare 403.
_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def generate_key() -> tuple[str, str, str]:
    """Return (full_key, key_hash, display_prefix). Full key is never stored."""
    full_key = KEY_PREFIX + secrets.token_urlsafe(32)
    return full_key, hash_key(full_key), full_key[:_PREFIX_DISPLAY_LEN]


def hash_key(full_key: str) -> str:
    return hashlib.sha256(full_key.encode("utf-8")).hexdigest()


def require_api_key(
    presented: str | None = Security(_api_key_header),
    db: DBSession = Depends(get_db),
) -> ApiKey | None:
    """
    FastAPI dependency. Returns the authenticated ApiKey row, or None when
    AUTH_ENABLED=false (local dev escape hatch).
    """
    if not settings.AUTH_ENABLED:
        return None

    if not presented:
        raise HTTPException(401, "Missing X-API-Key header.")

    record: ApiKey | None = (
        db.query(ApiKey).filter(ApiKey.key_hash == hash_key(presented)).one_or_none()
    )
    if record is None:
        raise HTTPException(401, "Invalid API key.")
    if record.revoked_at is not None:
        raise HTTPException(401, "This API key has been revoked.")

    # Best-effort usage tracking — never fail a valid request because the
    # bookkeeping write didn't land.
    try:
        record.last_used_at = datetime.now(timezone.utc)
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()

    return record
