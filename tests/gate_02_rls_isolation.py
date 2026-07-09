#!/usr/bin/env python3
"""Gate 02: RLS isolation — tenant A cannot read tenant B."""
import asyncio
import os
import sys
import uuid

from helpers import DSN, gate_skip, set_profile, tenant_conn

SCHEMA_DSN = os.getenv("SAGE_SCHEMA_DSN")


async def seed_profiles(profile_a: uuid.UUID, profile_b: uuid.UUID) -> bool:
    if not SCHEMA_DSN:
        print("  WARN: SAGE_SCHEMA_DSN not set; cannot seed profiles")
        return False
    try:
        conn = await tenant_conn(SCHEMA_DSN)
    except Exception as exc:
        print(f"  WARN: cannot seed profiles ({exc})")
        return False
    try:
        # remove leftovers from prior runs: fixed api_key_hash values collide
        # with the profiles_api_key_hash_key unique constraint
        await conn.execute("DELETE FROM profiles WHERE name IN ('gate02_a', 'gate02_b')")
        await conn.execute(
            "SELECT create_sage_profile($1, 'gate02_a', $2, 'hash_a')",
            profile_a,
            f"g02a{profile_a.hex[:12]}",
        )
        await conn.execute(
            "SELECT create_sage_profile($1, 'gate02_b', $2, 'hash_b')",
            profile_b,
            f"g02b{profile_b.hex[:12]}",
        )
        return True
    finally:
        await conn.close()


async def test() -> int:
    print("[Gate 02] RLS Isolation Test")
    try:
        conn = await tenant_conn()
    except ImportError:
        print("  SKIP: asyncpg not installed")
        return 1 if gate_skip("asyncpg not installed") else 0
    except Exception as exc:
        print(f"  SKIP: cannot connect ({exc})")
        return 1 if gate_skip(f"cannot connect ({exc})") else 0

    profile_a = uuid.uuid4()
    profile_b = uuid.uuid4()
    await seed_profiles(profile_a, profile_b)

    try:
        async with conn.transaction():
            await set_profile(conn, profile_a)
            await conn.execute(
                """
                INSERT INTO facts (profile_id, fact_type, text, text_hash)
                VALUES ($1, 'concept', 'secret_a', $2)
                ON CONFLICT DO NOTHING
                """,
                profile_a,
                f"hash_a_{profile_a.hex[:8]}",
            )

        async with conn.transaction():
            await set_profile(conn, profile_b)
            await conn.execute(
                """
                INSERT INTO facts (profile_id, fact_type, text, text_hash)
                VALUES ($1, 'concept', 'secret_b', $2)
                ON CONFLICT DO NOTHING
                """,
                profile_b,
                f"hash_b_{profile_b.hex[:8]}",
            )

        async with conn.transaction():
            await set_profile(conn, profile_a)
            leaked = await conn.fetch("SELECT text FROM facts WHERE text = 'secret_b'")
            assert len(leaked) == 0, "Cross-tenant read succeeded"

        print("  PASS: Tenant isolation enforced")
        return 0
    except AssertionError as exc:
        print(f"  FAIL: {exc}")
        return 1
    except Exception as exc:
        print(f"  FAIL: {exc}")
        return 1
    finally:
        await conn.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(test()))
