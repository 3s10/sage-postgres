#!/usr/bin/env python3
"""Seed a CI test profile and print the API key to stdout."""
from __future__ import annotations

import asyncio
import os
import secrets
import sys
import uuid

import asyncpg
from argon2 import PasswordHasher

SCHEMA_DSN = os.environ["SAGE_SCHEMA_DSN"]
# Fixed UUID so CI gates (06 migration dry-run, etc.) can reference the seeded profile.
CI_PROFILE_ID = uuid.UUID("00000000-0000-4000-8000-c10000000001")
_ph = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4)


async def main() -> None:
    profile_id = CI_PROFILE_ID
    api_key = secrets.token_hex(32)
    prefix = api_key[:16]
    key_hash = _ph.hash(api_key)
    conn = await asyncpg.connect(SCHEMA_DSN)
    try:
        await conn.fetchval(
            "SELECT create_sage_profile($1, $2, $3, $4)",
            profile_id,
            "ci-gate-runner",
            prefix,
            key_hash,
        )
    finally:
        await conn.close()
    print(api_key, end="")


if __name__ == "__main__":
    asyncio.run(main())
