"""DB fetch for /memory/context layer rows (R9-P2)."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import asyncpg

from sage_retrieval import keyword_rows, tune_hnsw_ef_search, vector_rows


@dataclass
class ContextLayerRows:
    profile_row: asyncpg.Record | None
    topic_rows: list[Any]
    vec_rows: list[dict]
    kw_rows: list[dict]
    msg_rows: list[Any]


async def fetch_context_layers(
    conn: asyncpg.Connection,
    *,
    profile_id: str,
    wanted: set[str],
    embedding: list[float],
    query: str | None,
    pool_k: int,
    hybrid: bool,
    conversation_uuid: uuid.UUID | None,
    recent_messages: int,
) -> ContextLayerRows:
    """Load raw rows for each requested context layer in one transaction."""
    profile_row = None
    if "profile" in wanted:
        profile_row = await conn.fetchrow(
            "SELECT profile_doc, profile_doc_updated_at FROM profiles WHERE id = $1",
            profile_id,
        )

    topic_rows: list[Any] = []
    if "topics" in wanted:
        topic_rows = await conn.fetch(
            "SELECT id, title, summary, updated_at FROM topic_tracks "
            "WHERE profile_id = $1 AND status = 'active' ORDER BY updated_at DESC",
            profile_id,
        )

    vec_rows: list[dict] = []
    kw_rows: list[dict] = []
    if "facts" in wanted:
        await tune_hnsw_ef_search(conn, pool_k)
        vec_rows = await vector_rows(conn, embedding, None, pool_k)
        if hybrid and query:
            kw_rows = await keyword_rows(conn, query, None, pool_k)

    msg_rows: list[Any] = []
    if "messages" in wanted and recent_messages > 0:
        if conversation_uuid is not None:
            msg_rows = await conn.fetch(
                """
                SELECT m.id, m.role, m.content, m.sequence_number, m.created_at,
                       c.hermes_session_id
                FROM messages m
                JOIN conversations c ON m.conversation_id = c.id
                WHERE m.profile_id = $1 AND m.conversation_id = $2
                ORDER BY m.created_at DESC
                LIMIT $3
                """,
                profile_id,
                conversation_uuid,
                recent_messages,
            )
        else:
            msg_rows = await conn.fetch(
                """
                SELECT m.id, m.role, m.content, m.sequence_number, m.created_at,
                       c.hermes_session_id
                FROM messages m
                JOIN conversations c ON m.conversation_id = c.id
                WHERE m.profile_id = $1
                ORDER BY m.created_at DESC
                LIMIT $2
                """,
                profile_id,
                recent_messages,
            )

    return ContextLayerRows(profile_row, topic_rows, vec_rows, kw_rows, msg_rows)
