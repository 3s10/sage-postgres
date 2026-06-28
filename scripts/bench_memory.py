"""Benchmark memory store + search round-trip."""
import asyncio
import os
import sys
import time
import uuid

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import asyncpg

DSN = os.environ.get("SAGE_DSN", "postgresql://sage_app@localhost/sage")
DIM = 384


async def main() -> None:
    profile_id = str(uuid.uuid4())
    conn = await asyncpg.connect(DSN)

    # Ensure schema present; create minimal fact
    text = "benchmark fact"
    fact_id = uuid.uuid4()
    embedding = [0.0] * DIM
    await conn.execute(
        "INSERT INTO facts (id, profile_id, fact_type, text, text_hash, source, confidence, metadata) VALUES ($1, $2, $3, $4, $5, $6, $7, $8)",
        fact_id, profile_id, "concept", text, "hash", "bench", 0.9, "{}",
    )
    await conn.execute(
        "INSERT INTO fact_embeddings_384 (fact_id, profile_id, embedding, model_version) VALUES ($1, $2, $3, $4)",
        fact_id, profile_id, embedding, "bench",
    )

    t0 = time.perf_counter()
    for _ in range(100):
        await conn.fetch(
            "SELECT f.id, fe.embedding <=> $3 AS distance FROM facts f "
            "JOIN fact_embeddings_384 fe ON f.id = fe.fact_id "
            "WHERE f.profile_id = $1 AND f.fact_type = $2 "
            "ORDER BY fe.embedding <=> $3 LIMIT 5",
            profile_id, "concept", embedding,
        )
    ms = (time.perf_counter() - t0) * 1000 / 100

    await conn.execute("DELETE FROM fact_embeddings_384 WHERE fact_id = $1", fact_id)
    await conn.execute("DELETE FROM facts WHERE id = $1", fact_id)
    await conn.close()

    print(f"memory_search_ms_per_call={ms:.3f}")


if __name__ == "__main__":
    asyncio.run(main())
