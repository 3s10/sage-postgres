"""
SAGE MCP Server — FastAPI HTTP bridge to PostgreSQL + pgvector memory.

PRD v1.3: Minimal implementation. One file. No abstractions nobody asked for.

Architecture:
- Uvicorn runs plain HTTP on localhost:8744
- nginx terminates TLS on 0.0.0.0:8743 (handles cert hot-reload)
- PostgreSQL with pgvector + RLS on Dell R740
- asyncpg pool with SET LOCAL profile_id per transaction
- API key validation via verify_api_key() SECURITY DEFINER function

ponytail: Rate limiting via simple in-memory dict + asyncio lock.
No slowapi dependency. No external Redis.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import time
from contextlib import asynccontextmanager
from typing import Annotated, Any

import asyncpg
import bcrypt
from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException, Request, status
from fastapi.responses import JSONResponse

# Load .env
dotenv_path = os.path.join(os.path.dirname(__file__), '.env')
load_dotenv(dotenv_path)

# Config — env-first with sane defaults
SAGE_DSN = os.getenv('SAGE_DSN', 'postgresql://sage_app:***@localhost/sage_memory')
SAGE_API_KEY = os.getenv('SAGE_API_KEY', 'change-me')
SAGE_RATE_LIMIT_RPM = int(os.getenv('SAGE_RATE_LIMIT_RPM', '100'))

# Rate limiting: profile_id -> list of timestamps
_rate_windows: dict[str, list[float]] = {}
_rate_lock = asyncio.Lock()

# PostgreSQL pool
_pool: asyncpg.Pool | None = None


async def _get_pool() -> asyncpg.Pool:
    """Lazy singleton pool."""
    global _pool
    if _pool is None:
        _pool = await asyncpg.create_pool(
            dsn=SAGE_DSN,
            min_size=1,
            max_size=20,
            command_timeout=30,
            init=_init_connection,
        )
    return _pool


async def _init_connection(conn: asyncpg.Connection) -> None:
    """Register pgvector types and set default profile on new connections."""
    # pgvector type registration
    # ponytail: load via simple query, not pgvector-python dep
    try:
        await conn.execute("SELECT 1 FROM pg_type WHERE typname = 'vector'")
    except Exception:
        pass  # pgvector extension may not be loaded; fail loudly in queries
    # Default profile for auth lookup
    await conn.execute("SET SESSION app.current_profile = 'default'")


@asynccontextmanager
async def _get_conn(profile_id: str = 'default'):
    """Yield a connection with SET LOCAL profile_id for RLS enforcement."""
    pool = await _get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "SET LOCAL app.current_profile = $1",
            profile_id,
        )
        yield conn


async def _check_rate_limit(profile_id: str) -> None:
    """Simple in-memory rate limiter: SAGE_RATE_LIMIT_RPM per minute."""
    now = time.time()
    window = 60.0  # 1 minute window

    async with _rate_lock:
        timestamps = _rate_windows.get(profile_id, [])
        # Filter to current window
        timestamps = [t for t in timestamps if now - t < window]
        if len(timestamps) >= SAGE_RATE_LIMIT_RPM:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "error": "rate_limit_exceeded",
                    "limit": SAGE_RATE_LIMIT_RPM,
                    "window_seconds": int(window),
                    "retry_after": int(window - (now - timestamps[0])),
                },
            )
        timestamps.append(now)
        _rate_windows[profile_id] = timestamps


async def _verify_api_key(profile_id: str, bearer_token: str | None) -> None:
    """Validate bearer token against profiles.api_key_hash via SECURITY DEFINER function."""
    if not bearer_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"error": "missing_authorization_header"},
        )

    async with _get_conn(profile_id='default') as conn:
        # Use SECURITY DEFINER function; sage_app has no direct SELECT on profiles
        result = await conn.fetchval(
            "SELECT verify_api_key($1, $2)",
            profile_id,
            bearer_token,
        )
        if not result:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"error": "invalid_api_key"},
            )


# FastAPI app
app = FastAPI(
    title="SAGE MCP Server",
    version="1.3.0",
    docs_url=None,  # ponytail: disable docs in production
    redoc_url=None,
)


@app.get("/health")
async def health():
    """Liveness probe: returns 200 if process up."""
    return {"status": "ok", "timestamp": time.time()}


@app.post("/api/v1/memory/search")
async def memory_search(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
):
    """Vector + keyword hybrid search."""
    body = await request.json()
    profile_id = body.get("profile_id", "default")

    # Validate
    token = authorization.split(" ", 1)[1] if authorization and authorization.startswith("Bearer ") else None
    await _verify_api_key(profile_id, token)
    await _check_rate_limit(profile_id)

    # Extract params
    query_text = body.get("query", "")
    embedding = body.get("embedding")
    top_k = min(int(body.get("top_k", 5)), 50)
    filters = body.get("filters", {})

    async with _get_conn(profile_id) as conn:
        # Hybrid search: vector similarity + optional text filter
        # ponytail: simple query first. Optimize later if needed.
        if embedding and len(embedding) == 384:
            rows = await conn.fetch(
                """
                SELECT
                    f.id AS fact_id,
                    f.text,
                    f.source,
                    fe.embedding <=> $1::vector AS score,
                    f.created_at
                FROM facts f
                JOIN fact_embeddings_384 fe ON fe.fact_id = f.id AND fe.profile_id = f.profile_id
                WHERE f.profile_id = $2
                ORDER BY fe.embedding <=> $1::vector
                LIMIT $3
                """,
                str(embedding),  # pgvector expects array literal string
                profile_id,
                top_k,
            )
        else:
            # Fallback: keyword search on text
            rows = await conn.fetch(
                """
                SELECT
                    id AS fact_id,
                    text,
                    source,
                    0.0 AS score,
                    created_at
                FROM facts
                WHERE profile_id = $1
                  AND text ILIKE $2
                ORDER BY created_at DESC
                LIMIT $3
                """,
                profile_id,
                f"%{query_text}%",
                top_k,
            )

    results = [
        {
            "fact_id": row["fact_id"],
            "text": row["text"],
            "score": float(row["score"]) if row["score"] is not None else 0.0,
            "source": row["source"],
        }
        for row in rows
    ]

    return {"results": results}


@app.post("/api/v1/memory/store")
async def memory_store(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
):
    """Store fact/node/edge."""
    body = await request.json()
    profile_id = body.get("profile_id", "default")
    store_type = body.get("type", "fact")

    token = authorization.split(" ", 1)[1] if authorization and authorization.startswith("Bearer ") else None
    await _verify_api_key(profile_id, token)
    await _check_rate_limit(profile_id)

    content = body.get("content", "")
    embedding = body.get("embedding")
    metadata = body.get("metadata", {})

    async with _get_conn(profile_id) as conn:
        if store_type == "fact":
            # Insert fact
            fact_id = await conn.fetchval(
                """
                INSERT INTO facts (text, source, profile_id)
                VALUES ($1, $2, $3)
                ON CONFLICT (text, profile_id) DO UPDATE SET updated_at = NOW()
                RETURNING id
                """,
                content,
                metadata.get("source", "memory"),
                profile_id,
            )

            # Insert embedding if provided
            if embedding and len(embedding) == 384:
                await conn.execute(
                    """
                    INSERT INTO fact_embeddings_384 (fact_id, profile_id, embedding, model_version)
                    VALUES ($1, $2, $3::vector, $4)
                    ON CONFLICT (fact_id, profile_id) DO UPDATE SET embedding = $3::vector, updated_at = NOW()
                    """,
                    fact_id,
                    profile_id,
                    str(embedding),
                    metadata.get("model_version", "sentence-transformers/all-MiniLM-L6-v2"),
                )

            return {"stored_id": fact_id, "type": "fact", "status": "success"}

        elif store_type == "node":
            label = metadata.get("label", content)
            kind = metadata.get("kind", "fact")
            node_id = await conn.fetchval(
                """
                INSERT INTO nodes (label, kind, source, profile_id)
                VALUES ($1, $2, $3, $4)
                ON CONFLICT (label, kind, profile_id) DO UPDATE SET updated_at = NOW()
                RETURNING id
                """,
                label,
                kind,
                metadata.get("source", "memory"),
                profile_id,
            )
            return {"stored_id": node_id, "type": "node", "status": "success"}

        elif store_type == "edge":
            source_id = metadata.get("source_id")
            target_id = metadata.get("target_id")
            relation = metadata.get("relation", "related_to")
            weight = metadata.get("weight", 1.0)
            confidence = metadata.get("confidence", 0.8)

            edge_id = await conn.fetchval(
                """
                INSERT INTO edges (source_id, target_id, relation, weight, confidence, evidence, profile_id)
                VALUES ($1, $2, $3, $4, $5, $6, $7)
                ON CONFLICT (source_id, target_id, relation, profile_id) DO UPDATE SET updated_at = NOW()
                RETURNING id
                """,
                source_id,
                target_id,
                relation,
                weight,
                confidence,
                content,
                profile_id,
            )
            return {"stored_id": edge_id, "type": "edge", "status": "success"}

        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"error": "unknown_store_type", "type": store_type},
            )


@app.post("/api/v1/memory/retrieve")
async def memory_retrieve(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
):
    """Retrieve by ID or nearest vector."""
    body = await request.json()
    profile_id = body.get("profile_id", "default")

    token = authorization.split(" ", 1)[1] if authorization and authorization.startswith("Bearer ") else None
    await _verify_api_key(profile_id, token)
    await _check_rate_limit(profile_id)

    fact_id = body.get("fact_id")
    embedding = body.get("embedding")
    top_k = min(int(body.get("top_k", 1)), 50)

    async with _get_conn(profile_id) as conn:
        if fact_id:
            row = await conn.fetchrow(
                "SELECT id, text, source, created_at FROM facts WHERE id = $1 AND profile_id = $2",
                fact_id,
                profile_id,
            )
            if not row:
                raise HTTPException(status_code=404, detail={"error": "not_found"})
            return {
                "fact_id": row["id"],
                "text": row["text"],
                "source": row["source"],
                "created_at": row["created_at"].isoformat() if row["created_at"] else None,
            }

        elif embedding and len(embedding) == 384:
            rows = await conn.fetch(
                """
                SELECT f.id AS fact_id, f.text, f.source, fe.embedding <=> $1::vector AS score
                FROM facts f
                JOIN fact_embeddings_384 fe ON fe.fact_id = f.id AND fe.profile_id = f.profile_id
                WHERE f.profile_id = $2
                ORDER BY fe.embedding <=> $1::vector
                LIMIT $3
                """,
                str(embedding),
                profile_id,
                top_k,
            )
            return {
                "results": [
                    {
                        "fact_id": row["fact_id"],
                        "text": row["text"],
                        "score": float(row["score"]) if row["score"] is not None else 0.0,
                        "source": row["source"],
                    }
                    for row in rows
                ]
            }

        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"error": "missing_retrieve_key", "expected": "fact_id or embedding"},
            )


@app.get("/api/v1/memory/context")
async def memory_context(
    authorization: Annotated[str | None, Header()] = None,
    profile_id: str = "default",
    conversation_id: str = "",
    limit: int = 50,
):
    """Get conversation context (episodic memory)."""
    token = authorization.split(" ", 1)[1] if authorization and authorization.startswith("Bearer ") else None
    await _verify_api_key(profile_id, token)
    await _check_rate_limit(profile_id)

    if limit > 200:
        limit = 200

    async with _get_conn(profile_id) as conn:
        rows = await conn.fetch(
            """
            SELECT role, content, timestamp, tokens, model
            FROM messages
            WHERE profile_id = $1 AND conversation_id = $2
            ORDER BY timestamp DESC
            LIMIT $3
            """,
            profile_id,
            conversation_id,
            limit,
        )

    return {
        "conversation_id": conversation_id,
        "messages": [
            {
                "role": row["role"],
                "content": row["content"],
                "timestamp": row["timestamp"].isoformat() if row["timestamp"] else None,
                "tokens": row["tokens"],
                "model": row["model"],
            }
            for row in reversed(rows)  # chronological order
        ],
    }


@app.post("/api/v1/memory/feedback")
async def memory_feedback(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
):
    """Submit retrieval miss for feedback loop."""
    body = await request.json()
    profile_id = body.get("profile_id", "default")

    token = authorization.split(" ", 1)[1] if authorization and authorization.startswith("Bearer ") else None
    await _verify_api_key(profile_id, token)
    await _check_rate_limit(profile_id)

    query = body.get("query", "")
    missing_node_id = body.get("missing_node_id")
    missing_edge_id = body.get("missing_edge_id")
    context = body.get("context", "")
    score_before = body.get("score_before")

    async with _get_conn(profile_id) as conn:
        feedback_id = await conn.fetchval(
            """
            INSERT INTO feedback (query, missing_node_id, missing_edge_id, context, score_before, profile_id)
            VALUES ($1, $2, $3, $4, $5, $6)
            RETURNING id
            """,
            query,
            missing_node_id,
            missing_edge_id,
            context,
            score_before,
            profile_id,
        )

    return {"feedback_id": feedback_id, "status": "submitted"}


# Startup/shutdown hooks
@app.on_event("startup")
async def startup():
    """Initialize connection pool on startup."""
    await _get_pool()
    print(f"SAGE MCP Server v1.3.0 ready — DSN: {SAGE_DSN.split('@')[-1]}")  # hide credentials


@app.on_event("shutdown")
async def shutdown():
    """Close connection pool on shutdown."""
    global _pool
    if _pool:
        await _pool.close()
        _pool = None
        print("Pool closed.")


# CLI entry point
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8744)
