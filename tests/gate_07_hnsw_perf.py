#!/usr/bin/env python3
"""
Gate 07: HNSW Performance Test
PRD v1.3 §18 Gate 7: 100k facts, <50ms top-5 similarity search.
"""
import asyncio, asyncpg, os, sys, time, numpy as np

DSN = os.getenv('SAGE_DSN', 'postgresql://sage_app:***@localhost/sage_memory')
TARGET_MS = 50
FACT_COUNT = 100_000

def random_embedding(dim=384):
    v = np.random.randn(dim).astype(np.float32)
    return v / np.linalg.norm(v)

async def test():
    print(f"[Gate 07] HNSW Performance Test ({FACT_COUNT} facts, target <{TARGET_MS}ms)")
    pool = await asyncpg.create_pool(dsn=DSN, min_size=1, max_size=5)
    try:
        async with pool.acquire() as conn:
            await conn.execute("SET LOCAL app.current_profile = 'gate07_perf'")

            # Check current count
            count = await conn.fetchval("SELECT COUNT(*) FROM facts WHERE profile_id = 'gate07_perf'")
            if count < FACT_COUNT:
                need = FACT_COUNT - count
                print(f"  Generating {need} test facts...")
                for i in range(need):
                    emb = random_embedding()
                    await conn.execute(
                        """
                        INSERT INTO facts (text, profile_id)
                        VALUES ($1, 'gate07_perf')
                        ON CONFLICT (text, profile_id) DO NOTHING
                        """,
                        f"perf_test_fact_{i}"
                    )
                    fact_id = await conn.fetchval(
                        "SELECT id FROM facts WHERE text = $1 AND profile_id = 'gate07_perf'",
                        f"perf_test_fact_{i}"
                    )
                    if fact_id:
                        await conn.execute(
                            """
                            INSERT INTO fact_embeddings_384 (fact_id, profile_id, embedding)
                            VALUES ($1, 'gate07_perf', $2::vector)
                            ON CONFLICT (fact_id, profile_id) DO NOTHING
                            """,
                            fact_id,
                            str(emb.tolist())
                        )

            # Run query with EXPLAIN ANALYZE
            query_emb = random_embedding()
            start = time.time()
            rows = await conn.fetch(
                """
                SELECT f.id, fe.embedding <=> $1::vector AS score
                FROM facts f
                JOIN fact_embeddings_384 fe ON fe.fact_id = f.id AND fe.profile_id = f.profile_id
                WHERE f.profile_id = 'gate07_perf'
                ORDER BY fe.embedding <=> $1::vector
                LIMIT 5
                """,
                str(query_emb.tolist())
            )
            elapsed_ms = (time.time() - start) * 1000

            if elapsed_ms < TARGET_MS:
                print(f"  PASS: {elapsed_ms:.1f}ms for top-5 (target: <{TARGET_MS}ms)")
                return 0
            else:
                print(f"  FAIL: {elapsed_ms:.1f}ms for top-5 (target: <{TARGET_MS}ms)")
                # Check if index scan is being used
                plan = await conn.fetch(
                    """
                    EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)
                    SELECT f.id FROM facts f
                    JOIN fact_embeddings_384 fe ON fe.fact_id = f.id AND fe.profile_id = f.profile_id
                    WHERE f.profile_id = 'gate07_perf'
                    ORDER BY fe.embedding <=> $1::vector
                    LIMIT 5
                    """,
                    str(query_emb.tolist())
                )
                plan_text = str(plan[0][0])
                if 'Index Scan' in plan_text or 'bitmap' in plan_text.lower():
                    print(f"  INFO: Index scan detected — consider tuning hnsw.ef_search or increasing fact count")
                else:
                    print(f"  WARN: No index scan detected — HNSW index may not be built")
                return 1
    finally:
        await pool.close()

if __name__ == '__main__':
    sys.exit(asyncio.run(test()))
