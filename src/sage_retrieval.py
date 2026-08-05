"""SAGE retrieval: the two search arms and their fusion (R7-C5).

Extracted from ``sage_mcp_server`` so retrieval logic can be read, tested and
changed without loading the HTTP server. Behaviour is unchanged — this module
is a move, not a rewrite.

Why it is its own module
------------------------
``sage_mcp_server`` is the one genuine monolith in this codebase: request
models, authentication, rate limiting, retrieval and every route in a single
file. Most of that is fine and works. Retrieval is the part that keeps
changing — hybrid FTS, RRF fusion, the legacy-exclusion flag and HNSW tuning
all landed as edits to it — so it is the part that earns a boundary.

The practical payoff is in the tests. Importing ``sage_mcp_server`` runs its
whole module-level configuration block: it validates ``SAGE_DSN``,
``SAGE_ENV`` and ``SAGE_WORKERS`` — raising ``SystemExit`` on any invalid
value — reconfigures root logging, and constructs the FastAPI app. That is why
every retrieval test opens with a defensive::

    os.environ.setdefault("SAGE_DSN", "postgresql://sage_app@localhost/sage")

This module does none of it. It imports with no environment set and cannot
terminate the interpreter, so retrieval logic can be exercised from a plain
REPL.

Two arms, one fusion
--------------------
``_vector_rows``  pgvector cosine nearest-neighbour over ``fact_embeddings_384``
``_keyword_rows`` Postgres full-text search over ``facts.text_tsv``
``rrf_merge``     reciprocal-rank fusion of the two

Both arms return the same plain-dict shape so the fusion never has to know
which produced a row. A keyword-only hit carries ``distance: None`` — it has no
vector distance, and callers treat that as "keep" rather than "score zero",
because an exact-term match is evidence independent of embedding geometry.

What stayed behind
------------------
``_validate_search_embedding`` remains in ``sage_mcp_server``: it raises
``HTTPException`` and is therefore an HTTP-layer concern, not a retrieval one.
Everything here is either pure or takes an ``asyncpg.Connection``.
"""

from __future__ import annotations

import asyncio
import math
import os

import asyncpg

from sage_db import set_tenant

# Standard reciprocal-rank-fusion constant; the same value the NapMem paper uses.
RRF_K = 60


def similarity_score(distance: float) -> float:
    """Map pgvector cosine distance to a [0,1] similarity.

    pgvector cosine distance is in [0, 2] for normalized vectors, so
    ``1 - distance`` can go negative for near-opposite vectors; clamped at 0.
    Clients floor on this value (``PREFETCH_SIMILARITY_FLOOR`` in the bundled
    Hermes client).

    Args:
        distance: cosine distance from pgvector's ``<=>`` operator.

    Returns:
        Similarity in [0, 1].
    """
    return max(0.0, 1.0 - distance)


def hybrid_enabled() -> bool:
    """Whether the FTS arm runs, from ``SAGE_HYBRID_SEARCH``.

    Read per call rather than at import so ops can flip the flag without a code
    change or restart, and so tests can monkeypatch the environment.
    """
    return os.getenv("SAGE_HYBRID_SEARCH", "off").strip().lower() == "on"


def exclude_legacy() -> bool:
    """Whether to hide legacy ``agent_memory`` turn blobs (NapMem Phase 2c).

    Default **on**: turn blobs are retrieval noise once episodic dual-write and
    typed extraction are in place. Set ``SAGE_EXCLUDE_LEGACY=off`` only when
    intentionally searching the legacy corpus. An explicit
    ``fact_type='agent_memory'`` request still returns them.
    """
    return os.getenv("SAGE_EXCLUDE_LEGACY", "on").strip().lower() == "on"


def fact_conditions(fact_type, params: list) -> str:
    """Build the shared WHERE tail for both retrieval arms (requires schema 10).

    Appends any bound values to ``params`` in place and returns SQL referring to
    them by position, so the caller keeps one parameter list across a query it
    assembles in pieces.

    Args:
        fact_type: a ``FactType`` to filter on, or None for no type filter.
        params: the caller's growing parameter list; mutated in place.

    Returns:
        A SQL fragment joined with AND, without the WHERE keyword.
    """
    conds = ["f.status = 'active'"]
    if fact_type:
        params.append(fact_type.value)
        conds.append(f"f.fact_type = ${len(params)}")
    elif exclude_legacy():
        conds.append("f.fact_type <> 'agent_memory'")
    return " AND ".join(conds)


async def tune_hnsw_ef_search(conn: asyncpg.Connection, top_k: int) -> None:
    """Raise ``hnsw.ef_search`` for this transaction so recall holds at high top_k.

    pgvector's default ``ef_search`` is 40; once ``top_k`` approaches that, the
    index starts missing true neighbours. Set transaction-locally (the ``true``
    third argument to ``set_config``) so it never leaks onto a pooled
    connection — a session-level set would silently change the cost profile of
    every later query on that connection (Fable review M-3).

    Args:
        conn: connection inside an open transaction.
        top_k: the caller's requested depth, or the per-arm pool for hybrid.
    """
    ef_search = max(top_k * 2, 40)
    await conn.execute("SELECT set_config('hnsw.ef_search', $1, true)", str(ef_search))


async def vector_rows(
    conn: asyncpg.Connection,
    embedding: list[float],
    fact_type,
    limit: int,
) -> list[dict]:
    """Vector arm: pgvector cosine top-N over *active* embeddings.

    ``fe.active`` (schema 17) mirrors ``facts.status`` so the partial HNSW
    index ``idx_fact_embeddings_384_hnsw_active`` can serve ANN without
    pulling superseded vectors into the candidate set.
    """
    params: list = [embedding]
    query = (
        "SELECT f.id, f.text, fe.embedding <=> $1 AS distance,\n"
        "       f.fact_type, f.source\n"
        "FROM facts f\n"
        "JOIN fact_embeddings_384 fe ON f.id = fe.fact_id\n"
    )
    query += "WHERE fe.active AND " + fact_conditions(fact_type, params) + "\n"
    params.append(limit)
    query += "ORDER BY fe.embedding <=> $1\n"
    query += "LIMIT $" + str(len(params)) + "\n"
    rows = await conn.fetch(query, *params)
    return [
        {
            "id": str(r["id"]),
            "text": r["text"],
            "distance": float(r["distance"]) if math.isfinite(r["distance"]) else None,
            "fact_type": r["fact_type"],
            "source": r["source"],
        }
        for r in rows
    ]


async def keyword_rows(
    conn: asyncpg.Connection,
    query_text: str,
    fact_type,
    limit: int,
) -> list[dict]:
    """Keyword arm: Postgres FTS over ``facts.text_tsv``, ranked by ``ts_rank``.

    Uses ``websearch_to_tsquery``, which never raises on arbitrary user input —
    unlike ``to_tsquery``, where an unbalanced quote or stray operator is a
    syntax error and would turn a user's question into a 500.

    Args:
        conn: connection inside an open transaction, with RLS context set.
        query_text: raw user query text.
        fact_type: optional ``FactType`` filter.
        limit: rows to return.

    Returns:
        Plain dicts in the same shape as ``vector_rows``, with
        ``distance: None`` — a keyword hit has no vector distance.
    """
    params: list = [query_text]
    query = (
        "WITH q AS (SELECT websearch_to_tsquery('english', $1) AS tsq)\n"
        "SELECT f.id, f.text, f.fact_type, f.source\n"
        "FROM facts f, q\n"
        "WHERE f.text_tsv @@ q.tsq\n"
    )
    query += "AND " + fact_conditions(fact_type, params) + "\n"
    params.append(limit)
    query += (
        "ORDER BY ts_rank(f.text_tsv, q.tsq) DESC\n"
        "LIMIT $" + str(len(params)) + "\n"
    )
    rows = await conn.fetch(query, *params)
    return [
        {
            "id": str(r["id"]),
            "text": r["text"],
            "distance": None,
            "fact_type": r["fact_type"],
            "source": r["source"],
        }
        for r in rows
    ]


def rrf_merge(vector: list[dict], keyword: list[dict], top_k: int) -> list[dict]:
    """Reciprocal-rank fusion over the two arms. Pure function.

    Rank-only fusion: cosine distance and ``ts_rank`` live on incomparable
    scales, so there is no score normalization and no weighting. Each arm
    contributes ``1 / (RRF_K + rank)`` per document, which is why a document
    ranked mid-table in *both* arms can outrank one that tops a single arm —
    agreement between independent signals is the evidence.

    When an id appears in both arms the distance-bearing (vector) row is kept,
    so the caller can still compute a similarity score for it.

    Args:
        vector: ranked rows from ``vector_rows``.
        keyword: ranked rows from ``keyword_rows``; may be empty.
        top_k: how many fused rows to return.

    Returns:
        Up to ``top_k`` rows, best first.
    """
    scores: dict[str, float] = {}
    best: dict[str, dict] = {}
    for rows in (vector, keyword):
        for i, row in enumerate(rows):
            rid = row["id"]
            scores[rid] = scores.get(rid, 0.0) + 1.0 / (RRF_K + i + 1)
            if rid not in best or (
                best[rid].get("distance") is None and row.get("distance") is not None
            ):
                best[rid] = row
    ranked = sorted(scores, key=scores.get, reverse=True)
    return [best[rid] for rid in ranked[:top_k]]


def hybrid_pool_k(top_k: int) -> int:
    """Per-arm candidate pool depth for RRF.

    Deeper per-arm pools fuse better — a document that ranks 12th in one arm
    and 15th in the other should be able to win, which it cannot if each arm
    only reports its top 5. Capped at 50 to respect the API's ``top_k <= 50``
    contract and bound the work per request.

    Args:
        top_k: caller's requested result count.

    Returns:
        Rows to request from each arm before fusion.
    """
    return min(top_k * 4, 50)


async def parallel_hybrid_arms(
    pool: asyncpg.Pool,
    profile_id: str,
    *,
    embedding: list[float],
    query_text: str,
    fact_type,
    pool_k: int,
) -> tuple[list[dict], list[dict]]:
    """Run vector + FTS arms concurrently on two pooled connections.

    Each arm sets its own transaction-local RLS tenant GUC. Faster than
    sequential awaits on one connection when both arms are non-trivial.
    """

    async def _vector_arm() -> list[dict]:
        async with pool.acquire() as conn:
            async with conn.transaction():
                await set_tenant(conn, profile_id)
                await tune_hnsw_ef_search(conn, pool_k)
                return await vector_rows(conn, embedding, fact_type, pool_k)

    async def _keyword_arm() -> list[dict]:
        async with pool.acquire() as conn:
            async with conn.transaction():
                await set_tenant(conn, profile_id)
                return await keyword_rows(conn, query_text, fact_type, pool_k)

    return await asyncio.gather(_vector_arm(), _keyword_arm())
