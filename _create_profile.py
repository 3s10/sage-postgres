#!/usr/bin/env python3
"""Create a named profile and print its API key.

Usage: SAGE_SCHEMA_DSN=postgresql://... python _create_profile.py [name]
Reads SAGE_SCHEMA_DSN from the environment or .env; never hardcode credentials.
"""
import asyncio
import os
import secrets
import sys
import uuid
from pathlib import Path

import asyncpg
from argon2 import PasswordHasher

ENV_FILE = Path(__file__).parent / ".env"


def schema_dsn() -> str:
    dsn = os.environ.get("SAGE_SCHEMA_DSN")
    if not dsn and ENV_FILE.exists():
        for line in ENV_FILE.read_text().splitlines():
            if line.startswith("SAGE_SCHEMA_DSN="):
                dsn = line.split("=", 1)[1].strip()
                break
    if not dsn:
        sys.exit("SAGE_SCHEMA_DSN not set and not found in .env")
    return dsn


async def main() -> None:
    name = sys.argv[1] if len(sys.argv) > 1 else "shared-agents"
    profile_id = uuid.uuid4()
    api_key = secrets.token_hex(32)
    prefix = api_key[:16]
    ph = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4)
    key_hash = ph.hash(api_key)

    conn = await asyncpg.connect(schema_dsn())
    try:
        await conn.fetchval(
            "SELECT create_sage_profile($1, $2, $3, $4)",
            profile_id,
            name,
            prefix,
            key_hash,
        )
    finally:
        await conn.close()
    print(f"PROFILE_ID={profile_id}")
    print(f"API_KEY={api_key}")
    print(f"PREFIX={prefix}")


asyncio.run(main())
