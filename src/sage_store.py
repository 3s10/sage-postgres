"""Shared fact + embedding upsert used by /memory/store and batch_store."""
from __future__ import annotations

import uuid

import asyncpg

FACT_UPSERT_SQL = """
INSERT INTO facts (id, profile_id, fact_type, text, text_hash, source, confidence, metadata)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
ON CONFLICT (profile_id, text_hash) DO UPDATE SET
    text = EXCLUDED.text,
    source = EXCLUDED.source,
    confidence = EXCLUDED.confidence,
    metadata = EXCLUDED.metadata,
    updated_at = NOW()
WHERE facts.text IS DISTINCT FROM EXCLUDED.text
   OR facts.confidence IS DISTINCT FROM EXCLUDED.confidence
   OR facts.metadata IS DISTINCT FROM EXCLUDED.metadata
"""

EMBEDDING_UPSERT_SQL = """
INSERT INTO fact_embeddings_384 (fact_id, profile_id, embedding, model_version)
VALUES ($1, $2, $3, $4)
ON CONFLICT (fact_id, profile_id) DO UPDATE SET
    embedding = EXCLUDED.embedding,
    model_version = EXCLUDED.model_version,
    updated_at = NOW()
"""


async def upsert_fact_with_embedding(
    conn: asyncpg.Connection,
    *,
    profile_id: str,
    fact_type: str,
    text: str,
    text_hash: str,
    source: str | None,
    confidence: float,
    metadata_json: str,
    embedding: list[float],
    model_version: str,
) -> str:
    """Upsert fact + embedding; return surviving fact id as str."""
    fact_id = uuid.uuid4()
    await conn.execute(
        FACT_UPSERT_SQL,
        fact_id, profile_id, fact_type, text, text_hash,
        source, confidence, metadata_json,
    )
    row = await conn.fetchrow(
        "SELECT id FROM facts WHERE profile_id = $1 AND text_hash = $2",
        profile_id, text_hash,
    )
    actual_fact_id = row["id"]
    await conn.execute(
        EMBEDDING_UPSERT_SQL,
        actual_fact_id, profile_id, embedding, model_version,
    )
    return str(actual_fact_id)
