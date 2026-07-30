"""
Operator CLI for API keys.

    python -m backend.cli create-key --name frontend
    python -m backend.cli list-keys
    python -m backend.cli revoke-key --prefix sr_AbC12xyz
    python -m backend.cli reap-stale

Run from the `session-reviewer/` directory (one level above `backend/`) so
the `backend.*` imports resolve, same as uvicorn and celery.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone

from .auth import generate_key
from .database import SessionLocal
from .models import ApiKey


# ASCII only in anything this CLI prints: the default Windows console is
# cp1252, where an em-dash renders as a replacement char.
def _fmt(dt: datetime | None) -> str:
    return dt.strftime("%Y-%m-%d %H:%M") if dt else "-"


def create_key(name: str) -> int:
    full_key, key_hash, prefix = generate_key()
    db = SessionLocal()
    try:
        db.add(ApiKey(name=name, key_hash=key_hash, prefix=prefix))
        db.commit()
    finally:
        db.close()

    print(f"\nAPI key created for {name!r}:\n")
    print(f"    {full_key}\n")
    print("This is the only time it will be shown - store it now.")
    print("Send it as the X-API-Key header, or put it in frontend/.env.local")
    print("as SESSION_REVIEWER_API_KEY.\n")
    return 0


def list_keys() -> int:
    db = SessionLocal()
    try:
        keys = db.query(ApiKey).order_by(ApiKey.created_at.desc()).all()
    finally:
        db.close()

    if not keys:
        print("No API keys yet. Mint one with: python -m backend.cli create-key --name <who>")
        return 0

    print(f"\n{'PREFIX':<14}{'NAME':<22}{'CREATED':<18}{'LAST USED':<18}STATUS")
    for k in keys:
        status = "revoked" if k.revoked_at else "active"
        print(f"{k.prefix:<14}{k.name:<22}{_fmt(k.created_at):<18}{_fmt(k.last_used_at):<18}{status}")
    print()
    return 0


def revoke_key(prefix: str) -> int:
    db = SessionLocal()
    try:
        matches = db.query(ApiKey).filter(ApiKey.prefix == prefix).all()
        if not matches:
            print(f"No API key with prefix {prefix!r}. Run list-keys to see them.", file=sys.stderr)
            return 1
        if len(matches) > 1:
            # Shouldn't happen (32 bytes of entropy), but refuse rather than
            # revoke the wrong key.
            print(f"{len(matches)} keys share prefix {prefix!r}; refusing to guess.", file=sys.stderr)
            return 1

        key = matches[0]
        if key.revoked_at:
            print(f"Key {prefix!r} ({key.name}) was already revoked on {_fmt(key.revoked_at)}.")
            return 0

        key.revoked_at = datetime.now(timezone.utc)
        db.commit()
        print(f"Revoked key {prefix!r} ({key.name}). It will be rejected from the next request on.")
        return 0
    finally:
        db.close()


def reap_stale() -> int:
    # Imported here, not at module scope: this pulls in the Celery app and the
    # whole transcriber stack (torch, whisperx). The key subcommands shouldn't
    # pay a multi-second ML import just to print a table.
    from .services.jobs.tasks import reap_stale_sessions

    n = reap_stale_sessions()
    print(f"Reaped {n} stale session(s)." if n else "No stale sessions.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m backend.cli", description="Session Reviewer admin CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_create = sub.add_parser("create-key", help="Mint a new API key")
    p_create.add_argument("--name", required=True, help="Who this key is for, e.g. 'frontend'")

    sub.add_parser("list-keys", help="List API keys (prefixes only — full keys aren't recoverable)")

    p_revoke = sub.add_parser("revoke-key", help="Revoke an API key by prefix")
    p_revoke.add_argument("--prefix", required=True, help="Key prefix from list-keys, e.g. sr_AbC12xyz")

    sub.add_parser(
        "reap-stale",
        help="Mark abandoned sessions (stuck in queued/downloading/transcribing/analyzing) as failed",
    )

    args = parser.parse_args(argv)

    if args.command == "create-key":
        return create_key(args.name)
    if args.command == "list-keys":
        return list_keys()
    if args.command == "revoke-key":
        return revoke_key(args.prefix)
    if args.command == "reap-stale":
        return reap_stale()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
