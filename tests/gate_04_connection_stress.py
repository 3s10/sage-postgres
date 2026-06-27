#!/usr/bin/env python3
"""
Gate 04: Connection Stress Test
PRD v1.3 §18 Gate 4: 50 concurrent connections, no pool exhaustion.
"""
import asyncio, asyncpg, os, sys, time

DSN = os.getenv('SAGE_DSN', 'postgresql://sage_app:***@localhost/sage_memory')
CONCURRENT = 50

async def worker(pool: asyncpg.Pool, worker_id: int) -> float:
    start = time.time()
    async with pool.acquire() as conn:
        await conn.execute("SET LOCAL app.current_profile = 'stress_test'")
        await conn.fetchval("SELECT COUNT(*) FROM facts")
    return time.time() - start

async def test():
    print(f"[Gate 04] Connection Stress Test ({CONCURRENT} concurrent)")
    pool = await asyncpg.create_pool(dsn=DSN, min_size=5, max_size=20, command_timeout=10)
    try:
        tasks = [worker(pool, i) for i in range(CONCURRENT)]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        errors = [r for r in results if isinstance(r, Exception)]
        durations = [r for r in results if not isinstance(r, Exception)]

        if errors:
            print(f"  FAIL: {len(errors)} errors out of {CONCURRENT}")
            for e in errors[:3]:
                print(f"    {type(e).__name__}: {e}")
            return 1

        avg = sum(durations) / len(durations)
        max_d = max(durations)
        print(f"  PASS: {CONCURRENT} concurrent OK")
        print(f"        avg={avg:.3f}s max={max_d:.3f}s")
        return 0
    finally:
        await pool.close()

if __name__ == '__main__':
    sys.exit(asyncio.run(test()))
