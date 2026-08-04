#!/usr/bin/env python3
"""SAGE operator CLI — profile provisioning and IoC-only credential response.

Policy (do not rotate keys on a schedule):
    Change API keys only when there is an **indication of compromise** (IoC).
    Routine rotation increases outage risk and teaches operators to treat keys as
    disposable — it does not improve security if keys were never exposed.

Requires SAGE_SCHEMA_DSN (schema owner / superuser). Never run on agent hosts;
never expose this script to the sage_app role.

Usage:
    python scripts/sage_admin.py profiles list
    python scripts/sage_admin.py profiles create shared-agents
    python scripts/sage_admin.py profiles compromise-response \\
        --profile <uuid> --reason "key in CI log" --confirm-ioc
    python scripts/sage_admin.py profiles compromise-response \\
        --profile <uuid> --reason "stolen laptop" --confirm-ioc --revoke-only
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import asyncpg
from argon2 import PasswordHasher

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
API_KEY_PREFIX_LEN = 16
_ph = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4, hash_len=32, salt_len=16)

IOC_HELP = """
Indications of compromise (examples — not an exhaustive list):
  - API key found in logs, git, chat, ticket, or public paste
  - Unauthorized reads/writes in pgAudit / memory inspector for this profile
  - sage.env or agent host confirmed stolen or malware-present
  - Former operator retained a copy of the key after offboarding
  - Abnormal API volume or cross-tenant probing from a known key prefix

NOT valid reasons (do not use this command):
  - Calendar / quarterly rotation
  - "Best practice" or compliance checkbox without a specific IoC
  - Pre-merge testing (create a throwaway profile instead)
"""


def schema_dsn() -> str:
    """Schema-owner DSN from env or .env — required for all subcommands."""
    dsn = os.environ.get("SAGE_SCHEMA_DSN")
    if not dsn and ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            if line.startswith("SAGE_SCHEMA_DSN="):
                dsn = line.split("=", 1)[1].strip()
                break
    if not dsn:
        sys.exit("SAGE_SCHEMA_DSN not set (schema owner required for admin CLI)")
    return dsn


def _require_ioc_confirm(args: argparse.Namespace) -> None:
    """Refuse compromise-response unless operator explicitly confirms IoC."""
    if getattr(args, "confirm_ioc", False):
        return
    print("REFUSED: compromise-response requires --confirm-ioc.", file=sys.stderr)
    print("SAGE policy: change secrets only on indication of compromise, not on a schedule.", file=sys.stderr)
    print(IOC_HELP, file=sys.stderr)
    sys.exit(2)


def _new_key_material() -> tuple[str, str, str]:
    """Return (full_api_key, prefix, argon2_hash)."""
    api_key = secrets.token_hex(32)
    prefix = api_key[:API_KEY_PREFIX_LEN]
    return api_key, prefix, _ph.hash(api_key)


def _audit_event(reason: str, *, revoke_only: bool) -> dict:
    """Metadata fragment appended to profiles.metadata.key_events."""
    return {
        "at": datetime.now(timezone.utc).isoformat(),
        "trigger": "ioc",
        "action": "revoke_only" if revoke_only else "reissue",
        "reason": reason[:500],
    }


async def cmd_profiles_list(conn: asyncpg.Connection) -> None:
    """Print profile id, name, key prefix (never hash or full key)."""
    rows = await conn.fetch(
        "SELECT id, name, api_key_prefix, created_at, updated_at FROM profiles ORDER BY created_at"
    )
    if not rows:
        print("(no profiles)")
        return
    for r in rows:
        print(
            f"{r['id']}\t{r['name']}\tprefix={r['api_key_prefix']}\t"
            f"updated={r['updated_at'].isoformat() if r['updated_at'] else '-'}"
        )


async def cmd_profiles_create(conn: asyncpg.Connection, name: str) -> None:
    """Create one profile and print the API key once (initial provisioning, not rotation)."""
    profile_id = uuid.uuid4()
    api_key, prefix, key_hash = _new_key_material()
    await conn.fetchval(
        "SELECT create_sage_profile($1, $2, $3, $4, $5)",
        profile_id,
        name,
        prefix,
        key_hash,
        json.dumps({"provisioned_by": "sage_admin.py"}),
    )
    print(f"PROFILE_ID={profile_id}")
    print(f"API_KEY={api_key}")
    print(f"PREFIX={prefix}")
    print("# Store API_KEY in ~/.hermes/sage.env (mode 600). This is initial issue, not IoC rotation.")


async def cmd_compromise_response(
    conn: asyncpg.Connection,
    profile_id: str,
    reason: str,
    *,
    revoke_only: bool,
) -> None:
    """Invalidate current key; optionally issue a new key for redeploy."""
    pid = uuid.UUID(profile_id)
    row = await conn.fetchrow("SELECT id, name FROM profiles WHERE id = $1", pid)
    if not row:
        sys.exit(f"profile not found: {profile_id}")

    event = _audit_event(reason, revoke_only=revoke_only)
    if revoke_only:
        # Lock out all holders immediately; no new key until operator re-runs without --revoke-only.
        _, prefix, key_hash = _new_key_material()
        # Discard api_key — nobody receives the new secret.
        del _
        api_key_out = None
    else:
        api_key, prefix, key_hash = _new_key_material()
        api_key_out = api_key

    await conn.execute(
        """
        UPDATE profiles
        SET api_key_prefix = $1,
            api_key_hash = $2,
            updated_at = NOW(),
            metadata = COALESCE(metadata, '{}'::jsonb) || jsonb_build_object(
                'key_events',
                COALESCE(metadata->'key_events', '[]'::jsonb) || $3::jsonb
            )
        WHERE id = $4
        """,
        prefix,
        key_hash,
        json.dumps([event]),
        pid,
    )

    # Structured audit line for journald / SIEM (no key material).
    print(
        f"ioc_key_response profile_id={pid} name={row['name']!r} "
        f"action={event['action']} reason={reason!r}"
    )
    if revoke_only:
        print("REVOKED: all clients with the previous key are locked out.")
        print("Re-run without --revoke-only when ready to issue a new key for redeploy.")
    else:
        print(f"PROFILE_ID={pid}")
        print(f"API_KEY={api_key_out}")
        print(f"PREFIX={prefix}")
        print("# Deploy this key to every agent using this profile, then verify with: sage-memory health")


async def main_async(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SAGE operator CLI (schema owner only)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("profiles", help="profile operations")
    p_sub = p_list.add_subparsers(dest="profile_cmd", required=True)

    p_sub.add_parser("list", help="list profiles (id, name, prefix)")

    p_create = p_sub.add_parser("create", help="create a new profile (initial key issue)")
    p_create.add_argument("name", nargs="?", default="shared-agents")

    p_ioc = p_sub.add_parser(
        "compromise-response",
        help="IoC-only: revoke and/or reissue API key (never for scheduled rotation)",
    )
    p_ioc.add_argument("--profile", required=True, help="profile UUID")
    p_ioc.add_argument(
        "--reason",
        required=True,
        help="specific indication of compromise (logged in metadata.key_events)",
    )
    p_ioc.add_argument(
        "--confirm-ioc",
        action="store_true",
        help="required: confirm this is a compromise response, not routine rotation",
    )
    p_ioc.add_argument(
        "--revoke-only",
        action="store_true",
        help="lock out old key immediately without printing a new key",
    )

    args = parser.parse_args(argv)

    if args.command == "profiles" and args.profile_cmd == "compromise-response":
        _require_ioc_confirm(args)
        if not args.reason.strip():
            sys.exit("--reason is required (describe the specific IoC)")

    dsn = schema_dsn()
    conn = await asyncpg.connect(dsn)
    try:
        if args.profile_cmd == "list":
            await cmd_profiles_list(conn)
        elif args.profile_cmd == "create":
            await cmd_profiles_create(conn, args.name)
        elif args.profile_cmd == "compromise-response":
            await cmd_compromise_response(
                conn,
                args.profile,
                args.reason.strip(),
                revoke_only=args.revoke_only,
            )
        else:
            parser.error(f"unknown profile subcommand: {args.profile_cmd}")
    finally:
        await conn.close()
    return 0


def main() -> int:
    return asyncio.run(main_async())


if __name__ == "__main__":
    raise SystemExit(main())
