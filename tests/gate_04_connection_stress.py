#!/usr/bin/env python3
"""Gate 04: Connection stress — concurrent pool usage."""
import asyncio
import sys
import uuid

from helpers import gate_skip, set_profile, tenant_conn


async def worker(profile_id: uuid.UUID, n: int) -> None:
    conn = await tenant_conn()
    try:
        async with conn.transaction():
            await set_profile(conn, profile_id)
            for _ in range(n):
                await conn.fetchval("SELECT 1")
    finally:
        await conn.close()


async def test() -> int:
    print("[Gate 04] Connection Stress Test")
    try:
        await tenant_conn()
    except ImportError:
        print("  SKIP: asyncpg not installed")
        return 1 if gate_skip("asyncpg not installed") else 0
    except Exception as exc:
        print(f"  SKIP: cannot connect ({exc})")
        return 1 if gate_skip(f"cannot connect ({exc})") else 0

    profile_id = uuid.uuid4()
    concurrent = 20
    try:
        await asyncio.gather(*[worker(profile_id, 5) for _ in range(concurrent)])
        print(f"  PASS: {concurrent} concurrent workers completed")
        return 0
    except Exception as exc:
        print(f"  FAIL: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(test()))
