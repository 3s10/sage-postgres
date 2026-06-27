#!/usr/bin/env python3
"""
Gate 01: RLS Isolation Test
PRD v1.3 §18 Gate 1: Verify tenant A cannot see tenant B's data.
"""
import asyncio, asyncpg, os, sys

DSN = os.getenv('SAGE_DSN', 'postgresql://sage_app:***@localhost/sage_memory')

async def test():
    print("[Gate 01] RLS Isolation Test")
    pool = await asyncpg.create_pool(dsn=DSN, min_size=1, max_size=2)
    try:
        # Create two profiles with data
        async with pool.acquire() as conn:
            await conn.execute("SET LOCAL app.current_profile = 'admin'")
            await conn.execute("INSERT INTO profiles (id) VALUES ('gate01_a'), ('gate01_b') ON CONFLICT DO NOTHING")

        async with pool.acquire() as conn:
            await conn.execute("SET LOCAL app.current_profile = 'gate01_a'")
            await conn.execute("INSERT INTO facts (text, profile_id) VALUES ('secret_a', 'gate01_a') ON CONFLICT DO NOTHING")

        async with pool.acquire() as conn:
            await conn.execute("SET LOCAL app.current_profile = 'gate01_b'")
            await conn.execute("INSERT INTO facts (text, profile_id) VALUES ('secret_b', 'gate01_b') ON CONFLICT DO NOTHING")

        # Test: gate01_a can only see secret_a
        async with pool.acquire() as conn:
            await conn.execute("SET LOCAL app.current_profile = 'gate01_a'")
            rows = await conn.fetch("SELECT text FROM facts WHERE profile_id = 'gate01_a'")
            assert len(rows) == 1 and rows[0]['text'] == 'secret_a', "Profile A isolation failed"

        # Test: gate01_a cannot see gate01_b's data
        async with pool.acquire() as conn:
            await conn.execute("SET LOCAL app.current_profile = 'gate01_a'")
            rows = await conn.fetch("SELECT text FROM facts WHERE profile_id = 'gate01_b'")
            assert len(rows) == 0, "Profile A leaked Profile B data"

        print("  PASS: Tenant isolation enforced")
        return 0
    except AssertionError as e:
        print(f"  FAIL: {e}")
        return 1
    except Exception as e:
        print(f"  FAIL: {e}")
        return 1
    finally:
        await pool.close()

if __name__ == '__main__':
    sys.exit(asyncio.run(test()))
