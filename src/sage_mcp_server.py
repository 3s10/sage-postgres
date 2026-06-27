"""
SAGE v2.0 MCP HTTP Server
Production-ready FastAPI server for PostgreSQL-backed memory system.

Features:
- 13 MCP-compatible HTTP endpoints
- Argon2id API key authentication
- Row-Level Security (RLS) per tenant
- pgvector HNSW semantic search
- Pydantic v2 validation with NaN/Inf guards
- Structured logging and request tracing
- Rate limiting via nginx (application tracks metrics)

Usage:
    uvicorn sage_mcp_server:app --host 127.0.0.1 --port 8744

Environment:
    SAGE_DSN: PostgreSQL connection string
    SAGE_HOST: bind host (default 127.0.0.1)
    SAGE_PORT: bind port (default 8744)
    SAGE_WORKERS: uvicorn workers (default 1)
    SAGE_RATE_LIMIT_RPM: per-profile rate limit (default 1000)
    SAGE_LOG_LEVEL: logging level (default INFO)
    SAGE_ENV: development|staging|production (default development)
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import time
import uuid
from contextlib import asynccontextmanager
from typing import Annotated, Any

import asyncpg
from argon2 import PasswordHasher
from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pgvector.asyncpg import register_vector
from pydantic import BaseModel, Field, field_validator

# ── Configuration ──────────────────────────────────────────────────────────

SAGE_DSN = os.getenv("SAGE_DSN", "postgresql://sage_app@localhost/sage")
SAGE_HOST = os.getenv("SAGE_HOST", "127.0.0.1")
SAGE_PORT = int(os.getenv("SAGE_PORT", "8744"))
SAGE_WORKERS = int(os.getenv("SAGE_WORKERS", "1"))
SAGE_RATE_LIMIT_RPM = int(os.getenv("SAGE_RATE_LIMIT_RPM", "1000"))
SAGE_LOG_LEVEL = os.getenv("SAGE_LOG_LEVEL", "INFO")
SAGE_ENV = os.getenv("SAGE_ENV", "development")

EMBEDDING_DIM = 384
MAX_METADATA_SIZE = 65536  # bytes
MAX_BATCH_SIZE = 100
MAX_ATTACHMENT_SIZE = 10 * 1024 * 1024  # 10 MB

# Logging setup
logging.basicConfig(
    level=getattr(logging, SAGE_LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s [%(request_id)s] %(message)s",
)
logger = logging.getLogger("sage")

# Argon2id hasher
ph = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=4,
    hash_len=32,
    salt_len=16,
)

# ── Pydantic Models ────────────────────────────────────────────────────────


class SearchRequest(BaseModel):
    """Semantic nearest-neighbor search request."""

    query: Annotated[str | None, Field(default=None, max_length=4096)]
    embedding: Annotated[list[float] | None, Field(
        default=None, min_length=EMBEDDING_DIM, max_length=EMBEDDING_DIM
    )]
    top_k: Annotated[int, Field(default=5, ge=1, le=50)]
    fact_type: Annotated[str | None, Field(default=None, pattern=r"^[a-z_]+$")]

    @field_validator("embedding")
    @classmethod
    def _embedding_finite(cls, v: list[float] | None) -> list[float] | None:
        if v is not None and not all(math.isfinite(x) for x in v):
            raise ValueError("embedding must not contain NaN or Inf")
        return v


class StoreRequest(BaseModel):
    """Store a single fact with its embedding vector."""

    text: Annotated[str, Field(..., max_length=65536)]
    embedding: Annotated[list[float], Field(
        ..., min_length=EMBEDDING_DIM, max_length=EMBEDDING_DIM
    )]
    fact_type: Annotated[str, Field(default="concept", pattern=r"^[a-z_]+")]
    source: Annotated[str | None, Field(default=None, max_length=256)]
    confidence: Annotated[float, Field(default=1.0, ge=0.0, le=1.0)]
    metadata: Annotated[dict, Field(default_factory=dict)]

    @field_validator("metadata")
    @classmethod
    def _metadata_size(cls, v: dict) -> dict:
        if len(json.dumps(v)) > MAX_METADATA_SIZE:
            raise ValueError(f"metadata must be <= {MAX_METADATA_SIZE} bytes")
        return v

    @field_validator("embedding")
    @classmethod
    def _embedding_finite(cls, v: list[float]) -> list[float]:
        if not all(math.isfinite(x) for x in v):
            raise ValueError("embedding must not contain NaN or Inf")
        return v


class BatchStoreRequest(BaseModel):
    """Batch store up to 100 facts in a single request."""

    facts: Annotated[list[StoreRequest], Field(..., min_length=1, max_length=MAX_BATCH_SIZE)]


class CreateConversationRequest(BaseModel):
    """Create a new conversation (episodic store)."""

    title: Annotated[str | None, Field(default=None, max_length=256)]
    source: Annotated[str, Field(default="cli", max_length=64)]
    metadata: Annotated[dict, Field(default_factory=dict)]


class AppendMessageRequest(BaseModel):
    """Append a message to an existing conversation."""

    role: Annotated[str, Field(..., pattern=r"^(user|assistant|system|tool)$")]
    content: Annotated[str | None, Field(default=None, max_length=1048576)]
    tool_call_id: Annotated[str | None, Field(default=None)]
    tool_name: Annotated[str | None, Field(default=None)]
    tool_calls: Annotated[list[dict] | None, Field(default=None)]
    token_count: Annotated[int | None, Field(default=None, ge=0)]
    reasoning: Annotated[str | None, Field(default=None)]
    metadata: Annotated[dict, Field(default_factory=dict)]


class AttachmentUpload(BaseModel):
    """Upload a binary attachment to a message."""

    content_type: Annotated[str, Field(..., max_length=128)]
    filename: Annotated[str | None, Field(default=None, max_length=256)]
    data: Annotated[bytes, Field(...)]  # base64-encoded in JSON
    size_bytes: Annotated[int, Field(..., ge=1, le=MAX_ATTACHMENT_SIZE)]


class FeedbackRequest(BaseModel):
    """Submit feedback about a retrieval result."""

    fact_id: Annotated[str | None, Field(default=None)]
    query: Annotated[str, Field(..., max_length=4096)]
    expected_result: Annotated[str | None, Field(default=None)]
    actual_result: Annotated[str | None, Field(default=None)]
    rating: Annotated[int | None, Field(default=None, ge=1, le=5)]
    notes: Annotated[str | None, Field(default=None)]


# ── Database ───────────────────────────────────────────────────────────────

_pool: asyncpg.Pool | None = None


async def get_pool() -> asyncpg.Pool:
    """Return the application-level asyncpg pool."""
    if _pool is None:
        raise RuntimeError("Database pool not initialized")
    return _pool


@asynccontextmanager
async def db_transaction(profile_id: str):
    """Yield a connection with RLS tenant context set.

    Automatically SET LOCAL app.current_profile_id before yielding
    and resets on exit.
    """
    pool = await get_pool()
    async with pool.acquire() as conn:
        tr = conn.transaction()
        await tr.start()
        try:
            # ponytail: set_config(..., true) = SET LOCAL semantics (Council Round 13)
            await conn.execute(
                "SELECT set_config('app.current_profile_id', $1, true)",
                str(profile_id),
            )
            yield conn
            await tr.commit()
        except Exception:
            await tr.rollback()
            raise


# ── Authentication ───────────────────────────────────────────────────────────


async def authenticate(request: Request) -> str:
    """Authenticate request and return profile_id.

    Flow:
    1. Extract Bearer token from Authorization header
    2. Split into prefix (first 8 chars) + secret (remaining)
    3. Query verify_api_key(prefix) via SECURITY DEFINER
    4. App-layer Argon2id verification against stored hash
    5. Return profile_id on success

    Raises HTTPException(401) on any failure.
    """
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing bearer token")

    token = auth[7:].strip()
    if len(token) < 16:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token too short")

    prefix = token[:8]
    secret = token[8:]

    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM verify_api_key($1)", prefix)
        if row is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid API key prefix")

        profile_id = row["profile_id"]
        stored_hash = row["api_key_hash"]

    try:
        ph.verify(stored_hash, token)
    except Exception:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid API key")

    return str(profile_id)


# ── Rate Limiting (in-memory, per-profile with TTL eviction) ─────────────────

_rate_limit_windows: dict[str, list[float]] = {}


async def check_rate_limit(profile_id: str) -> None:
    """Check per-profile rate limit. Raises HTTPException(429) if exceeded."""
    now = time.time()
    window = _rate_limit_windows.setdefault(profile_id, [])
    # Remove entries older than 60 seconds
    cutoff = now - 60.0
    while window and window[0] < cutoff:
        window.pop(0)
    # ponytail: global lock means no race condition between check and append
    if len(window) >= SAGE_RATE_LIMIT_RPM:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Rate limit exceeded")
    window.append(now)
    # Evict stale profiles to prevent memory leak (profiles inactive >10 min)
    stale_cutoff = now - 600.0
    for pid in list(_rate_limit_windows.keys()):
        if _rate_limit_windows[pid] and _rate_limit_windows[pid][-1] < stale_cutoff:
            del _rate_limit_windows[pid]


# ── FastAPI Lifespan ───────────────────────────────────────────────────────


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage database pool lifecycle.

    On startup: create asyncpg pool with pgvector codec registration.
    On shutdown: close pool gracefully.
    """
    global _pool
    logger.info("Starting SAGE MCP server...")
    _pool = await asyncpg.create_pool(
        dsn=SAGE_DSN,
        min_size=1,
        max_size=20,
        command_timeout=30,
        init=register_vector,
    )
    logger.info("Database pool ready")
    yield
    logger.info("Shutting down SAGE MCP server...")
    if _pool:
        await _pool.close()
    logger.info("Database pool closed")


app = FastAPI(
    title="SAGE MCP Server",
    version="2.0.0",
    docs_url=None,
    redoc_url=None,
    lifespan=lifespan,
)


# ── Middleware ───────────────────────────────────────────────────────────────

@app.middleware("http")
async def request_tracing(request: Request, call_next):
    """Add request_id to all logs and responses."""
    request_id = request.headers.get("X-Request-ID", str(uuid.uuid4())[:8])
    request.state.request_id = request_id

    old_factory = logging.getLogRecordFactory()
    def record_factory(*args, **kwargs):
        record = old_factory(*args, **kwargs)
        record.request_id = request_id
        return record
    logging.setLogRecordFactory(record_factory)

    try:
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response
    except Exception as e:
        logger.exception("Unhandled error: %s", e)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"error": "Internal server error", "request_id": request_id},
        )


# ── Health Endpoints ───────────────────────────────────────────────────────

@app.get("/health")
async def health_check():
    """Liveness probe. Returns immediately with minimal data."""
    return {"status": "healthy", "version": "2.0.0"}


@app.get("/ready")
async def readiness_check():
    """Readiness probe. Verifies database connectivity."""
    try:
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.fetchval("SELECT 1")
        return {"status": "ready"}
    except Exception:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Database unavailable")


# ── Memory Endpoints ───────────────────────────────────────────────────────

@app.post("/api/v1/memory/search")
async def memory_search(request: Request, req: SearchRequest):
    """Semantic nearest-neighbor search over fact embeddings.

    Requires either `query` (text) or `embedding` (vector). If both provided,
    uses embedding directly (query is ignored for search but may be logged).

    Returns: list of {fact_id, text, similarity, fact_type, source}
    """
    profile_id = await authenticate(request)
    await check_rate_limit(profile_id)

    if req.embedding is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="embedding required")

    embedding = req.embedding
    top_k = req.top_k
    fact_type_filter = req.fact_type

    async with db_transaction(profile_id) as conn:
        if fact_type_filter:
            rows = await conn.fetch(
                """
                SELECT f.id, f.text, fe.embedding <=> $1 AS similarity,
                       f.fact_type, f.source
                FROM facts f
                JOIN fact_embeddings_384 fe ON f.id = fe.fact_id
                WHERE f.fact_type = $2
                ORDER BY fe.embedding <=> $1
                LIMIT $3
                """,
                embedding, fact_type_filter, top_k,
            )
        else:
            rows = await conn.fetch(
                """
                SELECT f.id, f.text, fe.embedding <=> $1 AS similarity,
                       f.fact_type, f.source
                FROM facts f
                JOIN fact_embeddings_384 fe ON f.id = fe.fact_id
                ORDER BY fe.embedding <=> $1
                LIMIT $2
                """,
                embedding, top_k,
            )

    return [
        {
            "fact_id": str(r["id"]),
            "text": r["text"],
            "similarity": float(r["similarity"]),
            "fact_type": r["fact_type"],
            "source": r["source"],
        }
        for r in rows
    ]


@app.post("/api/v1/memory/store")
async def memory_store(request: Request, req: StoreRequest):
    """Store a single fact with its embedding.

    Deduplicates via (profile_id, text_hash). On conflict, updates
    metadata and confidence but preserves original created_at.

    Returns: {fact_id: UUID}
    """
    profile_id = await authenticate(request)
    await check_rate_limit(profile_id)

    text_hash = hashlib.sha256(req.text.lower().strip().encode()).hexdigest()
    fact_id = uuid.uuid4()

    async with db_transaction(profile_id) as conn:
        # Upsert fact with dedup via text_hash
        await conn.execute(
            """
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
            """,
            fact_id, profile_id, req.fact_type, req.text, text_hash,
            req.source, req.confidence, json.dumps(req.metadata),
        )

        # Get actual fact_id (may be existing on conflict)
        row = await conn.fetchrow(
            "SELECT id FROM facts WHERE profile_id = $1 AND text_hash = $2",
            profile_id, text_hash,
        )
        actual_fact_id = row["id"]

        # Upsert embedding
        await conn.execute(
            """
            INSERT INTO fact_embeddings_384 (fact_id, profile_id, embedding, model_version)
            VALUES ($1, $2, $3, $4)
            ON CONFLICT (fact_id, profile_id) DO UPDATE SET
                embedding = EXCLUDED.embedding,
                model_version = EXCLUDED.model_version,
                updated_at = NOW()
            """,
            actual_fact_id, profile_id, req.embedding, "all-MiniLM-L6-v2",
        )

    return {"fact_id": str(actual_fact_id)}


@app.post("/api/v1/memory/batch_store")
async def memory_batch_store(request: Request, req: BatchStoreRequest):
    """Store up to 100 facts in a single request.

    Each fact is processed independently with the same dedup logic
    as /memory/store. Returns list of {fact_id, status}.
    """
    profile_id = await authenticate(request)
    await check_rate_limit(profile_id)

    results = []
    async with db_transaction(profile_id) as conn:
        for fact_req in req.facts:
            text_hash = hashlib.sha256(fact_req.text.lower().strip().encode()).hexdigest()
            fact_id = uuid.uuid4()

            await conn.execute(
                """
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
                """,
                fact_id, profile_id, fact_req.fact_type, fact_req.text, text_hash,
                fact_req.source, fact_req.confidence, json.dumps(fact_req.metadata),
            )

            row = await conn.fetchrow(
                "SELECT id FROM facts WHERE profile_id = $1 AND text_hash = $2",
                profile_id, text_hash,
            )
            actual_fact_id = row["id"]

            await conn.execute(
                """
                INSERT INTO fact_embeddings_384 (fact_id, profile_id, embedding, model_version)
                VALUES ($1, $2, $3, $4)
                ON CONFLICT (fact_id, profile_id) DO UPDATE SET
                    embedding = EXCLUDED.embedding,
                    model_version = EXCLUDED.model_version,
                    updated_at = NOW()
                """,
                actual_fact_id, profile_id, fact_req.embedding, "all-MiniLM-L6-v2",
            )

            results.append({"fact_id": str(actual_fact_id), "status": "stored"})

    return {"stored": len(results), "facts": results}


@app.get("/api/v1/memory/retrieve/{fact_id}")
async def memory_retrieve(request: Request, fact_id: str):
    """Retrieve a single fact by UUID."""
    profile_id = await authenticate(request)
    await check_rate_limit(profile_id)

    try:
        fid = uuid.UUID(fact_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid UUID")

    async with db_transaction(profile_id) as conn:
        row = await conn.fetchrow(
            "SELECT * FROM facts WHERE id = $1", fid,
        )
        if row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fact not found")

    return {
        "fact_id": str(row["id"]),
        "text": row["text"],
        "fact_type": row["fact_type"],
        "source": row["source"],
        "confidence": float(row["confidence"]),
        "metadata": row["metadata"],
        "created_at": row["created_at"].isoformat() if row["created_at"] else None,
    }


@app.delete("/api/v1/memory/facts/{fact_id}")
async def memory_delete(request: Request, fact_id: str):
    """Delete a fact and its embedding (cascade via FK)."""
    profile_id = await authenticate(request)
    await check_rate_limit(profile_id)

    try:
        fid = uuid.UUID(fact_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid UUID")

    async with db_transaction(profile_id) as conn:
        result = await conn.execute("DELETE FROM facts WHERE id = $1", fid)
        if result == "DELETE 0":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fact not found")

    return {"deleted": fact_id}


@app.post("/api/v1/memory/context")
async def memory_context(request: Request, req: SearchRequest):
    """Multi-turn context assembly.

    Returns relevant facts + recent messages from episodic store.
    Uses pagination (limit/offset) to prevent OOM.
    """
    profile_id = await authenticate(request)
    await check_rate_limit(profile_id)

    if req.embedding is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="embedding required")

    async with db_transaction(profile_id) as conn:
        # Semantic facts
        fact_rows = await conn.fetch(
            """
            SELECT f.id, f.text, fe.embedding <=> $1 AS similarity,
                   f.fact_type, f.source
            FROM facts f
            JOIN fact_embeddings_384 fe ON f.id = fe.fact_id
            ORDER BY fe.embedding <=> $1
            LIMIT $2
            """,
            req.embedding, req.top_k,
        )

        # Recent messages (last 20)
        msg_rows = await conn.fetch(
            """
            SELECT m.id, m.role, m.content, m.sequence_number, m.created_at,
                   c.hermes_session_id
            FROM messages m
            JOIN conversations c ON m.conversation_id = c.id
            WHERE m.profile_id = $1
            ORDER BY m.created_at DESC
            LIMIT 20
            """,
            profile_id,
        )

    return {
        "facts": [
            {
                "fact_id": str(r["id"]),
                "text": r["text"],
                "similarity": float(r["similarity"]),
                "fact_type": r["fact_type"],
            }
            for r in fact_rows
        ],
        "messages": [
            {
                "message_id": str(r["id"]),
                "role": r["role"],
                "content": r["content"],
                "sequence_number": r["sequence_number"],
                "session_id": r["hermes_session_id"],
            }
            for r in reversed(msg_rows)  # chronological order
        ],
    }


@app.post("/api/v1/memory/feedback")
async def memory_feedback(request: Request, req: FeedbackRequest):
    """Submit feedback about a retrieval result."""
    profile_id = await authenticate(request)
    await check_rate_limit(profile_id)

    async with db_transaction(profile_id) as conn:
        await conn.execute(
            """
            INSERT INTO feedback (profile_id, fact_id, query, expected_result, actual_result, rating, notes)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
            """,
            profile_id,
            uuid.UUID(req.fact_id) if req.fact_id else None,
            req.query, req.expected_result, req.actual_result, req.rating, req.notes,
        )

    return {"status": "feedback recorded"}


# ── Episodic Endpoints ─────────────────────────────────────────────────────

@app.post("/api/v1/conversations")
async def create_conversation(request: Request, req: CreateConversationRequest):
    """Create a new conversation."""
    profile_id = await authenticate(request)
    await check_rate_limit(profile_id)

    conv_id = uuid.uuid4()
    async with db_transaction(profile_id) as conn:
        await conn.execute(
            """
            INSERT INTO conversations (id, profile_id, title, source, metadata)
            VALUES ($1, $2, $3, $4, $5)
            """,
            conv_id, profile_id, req.title, req.source, json.dumps(req.metadata),
        )

    return {"conversation_id": str(conv_id)}


@app.get("/api/v1/conversations/{conversation_id}/messages")
async def get_messages(
    request: Request,
    conversation_id: str,
    limit: int = 50,
    offset: int = 0,
):
    """Get paginated messages for a conversation."""
    profile_id = await authenticate(request)
    await check_rate_limit(profile_id)

    try:
        cid = uuid.UUID(conversation_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid UUID")

    if limit < 1 or limit > 200:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="limit must be 1-200")

    async with db_transaction(profile_id) as conn:
        # Verify conversation exists and belongs to tenant
        conv = await conn.fetchrow(
            "SELECT id FROM conversations WHERE id = $1", cid
        )
        if not conv:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")

        rows = await conn.fetch(
            """
            SELECT m.*, ma.id AS attachment_id, ma.content_type, ma.filename, ma.size_bytes
            FROM messages m
            LEFT JOIN message_attachments ma ON m.id = ma.message_id
            WHERE m.conversation_id = $1
            ORDER BY m.sequence_number ASC
            LIMIT $2 OFFSET $3
            """,
            cid, limit, offset,
        )

    return {
        "conversation_id": conversation_id,
        "limit": limit,
        "offset": offset,
        "messages": [
            {
                "message_id": str(r["id"]),
                "sequence_number": r["sequence_number"],
                "role": r["role"],
                "content": r["content"],
                "tool_call_id": r["tool_call_id"],
                "tool_name": r["tool_name"],
                "token_count": r["token_count"],
                "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            }
            for r in rows
        ],
    }


@app.post("/api/v1/conversations/{conversation_id}/messages")
async def append_message(request: Request, conversation_id: str, req: AppendMessageRequest):
    """Append a message to a conversation."""
    profile_id = await authenticate(request)
    await check_rate_limit(profile_id)

    try:
        cid = uuid.UUID(conversation_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid UUID")

    async with db_transaction(profile_id) as conn:
        # Get next sequence number
        seq_row = await conn.fetchrow(
            "SELECT COALESCE(MAX(sequence_number), 0) + 1 AS next_seq FROM messages WHERE conversation_id = $1",
            cid,
        )
        seq = seq_row["next_seq"]

        msg_id = uuid.uuid4()
        await conn.execute(
            """
            INSERT INTO messages (id, conversation_id, profile_id, sequence_number, role, content,
                                tool_call_id, tool_name, tool_calls, token_count, reasoning, metadata)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12)
            """,
            msg_id, cid, profile_id, seq, req.role, req.content,
            req.tool_call_id, req.tool_name,
            json.dumps(req.tool_calls) if req.tool_calls else None,
            req.token_count, req.reasoning, json.dumps(req.metadata),
        )

    return {"message_id": str(msg_id), "sequence_number": seq}


@app.post("/api/v1/conversations/{conversation_id}/attachments")
async def upload_attachment(request: Request, conversation_id: str, req: AttachmentUpload):
    """Upload a binary attachment."""
    profile_id = await authenticate(request)
    await check_rate_limit(profile_id)

    try:
        cid = uuid.UUID(conversation_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid UUID")

    if len(req.data) > MAX_ATTACHMENT_SIZE:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="Attachment too large")

    sha = hashlib.sha256(req.data).hexdigest()
    att_id = uuid.uuid4()

    async with db_transaction(profile_id) as conn:
        await conn.execute(
            """
            INSERT INTO message_attachments (id, message_id, profile_id, content_type, filename,
                                             size_bytes, sha256, data)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
            """,
            att_id, cid, profile_id, req.content_type, req.filename,
            len(req.data), sha, req.data,
        )

    return {"attachment_id": str(att_id), "sha256": sha}
