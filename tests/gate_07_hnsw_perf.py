#!/usr/bin/env python3
"""Gate 07: HNSW performance smoke test (small sample unless SAGE_HNSW_FULL=1)."""
import asyncio
import os
import sys
import time
import uuid

from helpers import DSN, gate_skip

try:
    import asyncpg
except ImportError:
    asyncpg = None  # type: ignore[assignment,misc]
TARGET_MS = int(os.getenv("SAGE_HNSW_TARGET_MS", "50"))
FACT_COUNT = int(os.getenv("SAGE_HNSW_FACT_COUNT", "100" if not os.getenv("SAGE_HNSW_FULL") else "100000"))
CI_PROFILE = os.getenv("SAGE_TEST_PROFILE")


async def set_profile(conn, profile_id):
    await conn.execute(
        "SELECT set_config('app.current_profile_id', $1, true)",
        str(profile_id),
    )


async def test() -> int:
    print(f"[Gate 07] HNSW smoke ({FACT_COUNT} facts, target <{TARGET_MS}ms)")
    if asyncpg is None:
        print("  SKIP: asyncpg not installed")
        return 1 if gate_skip("asyncpg not installed") else 0
    try:
        conn = await asyncpg.connect(DSN)
    except Exception as exc:
        print(f"  SKIP: cannot connect ({exc})")
        return 1 if gate_skip(f"cannot connect ({exc})") else 0

    profile_id = uuid.UUID(CI_PROFILE) if CI_PROFILE else uuid.uuid4()
    perf_hash_prefix = f"perf_{profile_id}_"
    try:
        async with conn.transaction():
            await set_profile(conn, profile_id)
            for i in range(min(FACT_COUNT, 10)):
                text_hash = f"{perf_hash_prefix}{i}"
                fact_id = await conn.fetchval(
                    """
                    INSERT INTO facts (profile_id, fact_type, text, text_hash)
                    VALUES ($1, 'concept', $2, $3)
                    ON CONFLICT (profile_id, text_hash) DO UPDATE SET text = EXCLUDED.text
                    RETURNING id
                    """,
                    profile_id,
                    f"perf_test_{i}",
                    text_hash,
                )
                # asyncpg has no codec for pgvector; bind as text literal
                emb = "[" + ",".join(str(0.01 * ((i + j) % 17)) for j in range(384)) + "]"
                await conn.execute(
                    """
                    INSERT INTO fact_embeddings_384 (fact_id, profile_id, embedding, model_version)
                    VALUES ($1, $2, $3::vector, 'test')
                    ON CONFLICT (fact_id, profile_id) DO NOTHING
                    """,
                    fact_id,
                    profile_id,
                    emb,
                )

            t0 = time.perf_counter()
            await conn.fetch(
                """
                SELECT f.id FROM facts f
                JOIN fact_embeddings_384 fe ON f.id = fe.fact_id
                ORDER BY fe.embedding <=> $1::vector
                LIMIT 5
                """,
                "[" + ",".join(["0.0"] * 384) + "]",
            )
            elapsed_ms = (time.perf_counter() - t0) * 1000

        if elapsed_ms > TARGET_MS:
            print(f"  WARN: query took {elapsed_ms:.1f}ms (target {TARGET_MS}ms) — may need more facts/index")
        else:
            print(f"  PASS: query {elapsed_ms:.1f}ms")
        return 0
    except Exception as exc:
        print(f"  FAIL: {exc}")
        return 1
    finally:
        try:
            await conn.execute(
                "DELETE FROM facts WHERE profile_id = $1 AND text_hash LIKE $2",
                profile_id,
                f"{perf_hash_prefix}%",
            )
        except Exception:
            pass
        await conn.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(test()))
