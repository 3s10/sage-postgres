"""Context layer fetch, budgeting, and payload assembly (R7-C1 / R9)."""
from __future__ import annotations

import math
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import asyncpg

from sage_retrieval import keyword_rows, rrf_merge, similarity_score, tune_hnsw_ef_search, vector_rows

TRUNCATION_MARKER = " …[truncated]"


@dataclass
class ContextLayerRows:
    profile_row: asyncpg.Record | None
    topic_rows: list[Any]
    vec_rows: list[dict]
    kw_rows: list[dict]
    msg_rows: list[Any]


def item_chars(item: dict, text_keys: tuple[str, ...]) -> int:
    return sum(len(item[k]) for k in text_keys if item.get(k))


def fit_items(
    items: list[dict],
    text_keys: tuple[str, ...],
    remaining: int | float,
) -> tuple[list[dict], int, int]:
    kept: list[dict] = []
    used = 0
    for item in items:
        cost = item_chars(item, text_keys)
        if used + cost > remaining:
            break
        kept.append(item)
        used += cost
    return kept, used, len(items) - len(kept)


def fit_text(text: str, remaining: int | float) -> tuple[str, int, bool]:
    if not text:
        return "", 0, False
    if len(text) <= remaining:
        return text, len(text), False
    if remaining <= len(TRUNCATION_MARKER):
        return "", 0, True
    cut = text[: remaining - len(TRUNCATION_MARKER)] + TRUNCATION_MARKER
    return cut, len(cut), True


def budget_report(limit: int, used: int, dropped: dict[str, int]) -> dict:
    return {
        "limit_chars": limit,
        "used_chars": used,
        "dropped": {k: v for k, v in dropped.items() if v},
    }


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
    fact_vec_rows: list[dict] | None = None,
    fact_kw_rows: list[dict] | None = None,
) -> ContextLayerRows:
    """Load raw rows for each requested context layer in one transaction.

    When ``fact_vec_rows`` is provided (parallel hybrid path), fact arms are
    not re-queried on this connection.
    """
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
        if fact_vec_rows is not None:
            vec_rows = fact_vec_rows
            kw_rows = fact_kw_rows or []
        else:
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


def assemble_context_payload(
    layers: ContextLayerRows,
    *,
    wanted: set[str],
    budget_chars: int,
    top_k: int,
    hybrid: bool,
    content_trust: str,
    layer_names: tuple[str, ...],
    on_facts_shaped: Callable[[list[dict]], None] | None = None,
) -> dict:
    """Shape fetched rows into a budgeted /memory/context response body."""
    remaining: int | float = budget_chars if budget_chars > 0 else math.inf
    used = 0
    dropped: dict[str, int] = {}
    payload: dict = {}

    if "profile" in wanted:
        doc = (layers.profile_row["profile_doc"] if layers.profile_row else "") or ""
        text, cost, truncated = fit_text(doc, remaining)
        remaining -= cost
        used += cost
        payload["profile"] = {
            "text": text,
            "updated_at": (
                layers.profile_row["profile_doc_updated_at"].isoformat()
                if layers.profile_row and layers.profile_row["profile_doc_updated_at"]
                else None
            ),
            "truncated": truncated,
        }

    if "topics" in wanted:
        topics = [
            {
                "id": str(r["id"]),
                "title": r["title"],
                "summary": r["summary"],
                "updated_at": r["updated_at"].isoformat(),
            }
            for r in layers.topic_rows
        ]
        kept, cost, n_dropped = fit_items(topics, ("title", "summary"), remaining)
        remaining -= cost
        used += cost
        dropped["topics"] = n_dropped
        payload["topics"] = kept

    if "facts" in wanted:
        fact_items = rrf_merge(layers.vec_rows, layers.kw_rows, top_k) if hybrid else layers.vec_rows
        facts = [
            {
                "fact_id": m["id"],
                "text": m["text"],
                "distance": m["distance"],
                "score": similarity_score(m["distance"]) if m["distance"] is not None else None,
                "fact_type": m["fact_type"],
                "source": m["source"],
            }
            for m in fact_items
        ]
        if on_facts_shaped is not None:
            on_facts_shaped(facts)
        kept, cost, n_dropped = fit_items(facts, ("text",), remaining)
        remaining -= cost
        used += cost
        dropped["facts"] = n_dropped
        payload["facts"] = kept

    if "messages" in wanted:
        messages = [
            {
                "message_id": str(r["id"]),
                "role": r["role"],
                "content": r["content"],
                "sequence_number": r["sequence_number"],
                "session_id": r["hermes_session_id"],
            }
            for r in layers.msg_rows
        ]
        kept, cost, n_dropped = fit_items(messages, ("content",), remaining)
        used += cost
        dropped["messages"] = n_dropped
        payload["messages"] = list(reversed(kept))

    payload["content_trust"] = {layer: content_trust for layer in layer_names if layer in wanted}
    payload["budget"] = budget_report(budget_chars, used, dropped)
    return payload
