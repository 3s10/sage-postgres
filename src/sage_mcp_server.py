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
- In-memory per-profile rate limiting (nginx may add edge limits)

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

import asyncio
import base64
import binascii
import hashlib
import json
import logging
import math
import os
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager
from contextvars import ContextVar
from typing import Annotated

import asyncpg
from asyncpg.exceptions import CheckViolationError
from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pgvector.asyncpg import register_vector
from pydantic import BaseModel, Field, field_validator

from pii_guard import PiiPolicy
from sage_auth import AuthenticationError, verify_bearer_token
from sage_guard import DEFAULT_POLICY, PiiRejectionError, guard_json, guard_text, scan_attachment
from sage_types import FactType

# ── Configuration ──────────────────────────────────────────────────────────

def _require_dsn() -> str:
    """SAGE_DSN from env or die at import — the server is useless without it."""
    dsn = os.getenv("SAGE_DSN", "postgresql://sage_app@localhost/sage")
    if not dsn or "://" not in dsn:
        raise SystemExit(f"SAGE_DSN must be a valid PostgreSQL connection string, got {dsn!r}")
    return dsn


def _env_int(name: str, default: int) -> int:
    """Integer env var with default; dies loudly on non-numeric values."""
    raw = os.getenv(name, str(default))
    try:
        return int(raw)
    except ValueError as exc:
        raise SystemExit(f"{name} must be an integer, got {raw!r}") from exc


SAGE_DSN = _require_dsn()
SAGE_HOST = os.getenv("SAGE_HOST", "127.0.0.1")
SAGE_PORT = _env_int("SAGE_PORT", 8744)
SAGE_WORKERS = _env_int("SAGE_WORKERS", 1)
if SAGE_WORKERS > 1:
    raise SystemExit(
        "SAGE_WORKERS > 1 is not supported until a shared rate-limit backend exists. "
        "Use SAGE_WORKERS=1 (default)."
    )
SAGE_RATE_LIMIT_RPM = _env_int("SAGE_RATE_LIMIT_RPM", 1000)
# Max *failed* auth attempts per source IP per minute. Checked before the Argon2
# verify to bound password-hashing CPU under a bad-token flood, but only failures
# count — so legitimate clients (which succeed) are never throttled by it and the
# per-profile throughput limit above is unaffected (Fable review M-1).
SAGE_AUTH_FAILURE_LIMIT = _env_int("SAGE_AUTH_FAILURE_LIMIT", 50)
SAGE_LOG_LEVEL = os.getenv("SAGE_LOG_LEVEL", "INFO")
SAGE_ENV = os.getenv("SAGE_ENV", "development")
if SAGE_ENV not in {"development", "staging", "production"}:
    raise SystemExit(f"SAGE_ENV must be development|staging|production, got {SAGE_ENV!r}")
SAGE_PII_POLICY = DEFAULT_POLICY

EMBEDDING_DIM = 384
EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
API_KEY_PREFIX_LEN = 16
MAX_METADATA_SIZE = 65536  # bytes
MAX_BATCH_SIZE = 100
BATCH_STORE_CHUNK = 20  # max facts per transaction (R3-P4: shorter row locks)
MAX_ATTACHMENT_SIZE = 10 * 1024 * 1024  # 10 MB
# Text-like only until async malware scanning exists (adversarial review H3).
ALLOWED_ATTACHMENT_TYPES = frozenset({
    "text/plain",
    "text/markdown",
    "text/csv",
    "application/json",
    "application/xml",
})

# Logging setup
logging.basicConfig(
    level=getattr(logging, SAGE_LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s [%(request_id)s] %(message)s",
)
logger = logging.getLogger("sage")
_request_id_ctx: ContextVar[str] = ContextVar("request_id", default="-")


class _RequestIdFilter(logging.Filter):
    """Logging filter injecting the per-request id (contextvar) into records."""
    def filter(self, record: logging.LogRecord) -> bool:
        """Stamp record.request_id from the request contextvar; always logs."""
        record.request_id = _request_id_ctx.get()
        return True


logger.addFilter(_RequestIdFilter())

# ── Pydantic Models ────────────────────────────────────────────────────────


class SearchRequest(BaseModel):
    """Semantic nearest-neighbor search request."""

    query: Annotated[str | None, Field(default=None, max_length=4096)]
    embedding: Annotated[list[float] | None, Field(
        default=None, min_length=EMBEDDING_DIM, max_length=EMBEDDING_DIM
    )]
    top_k: Annotated[int, Field(default=5, ge=1, le=50)]
    fact_type: Annotated[FactType | None, Field(default=None)]
    # Optional: scope /memory/context recent-messages to one conversation.
    # When omitted, context returns the profile's most recent messages globally
    # (backward-compatible). /memory/search ignores this field. (Fable review M-4)
    conversation_id: Annotated[str | None, Field(default=None)]

    @field_validator("embedding")
    @classmethod
    def _embedding_finite(cls, v: list[float] | None) -> list[float] | None:
        """Reject NaN/inf embedding components (cosine distance undefined)."""
        if v is not None and not all(math.isfinite(x) for x in v):
            raise ValueError("embedding must not contain NaN or Inf")
        return v


class StoreRequest(BaseModel):
    """Store a single fact with its embedding vector."""

    text: Annotated[str, Field(..., max_length=65536)]
    embedding: Annotated[list[float], Field(
        ..., min_length=EMBEDDING_DIM, max_length=EMBEDDING_DIM
    )]
    fact_type: Annotated[FactType, Field(default=FactType.CONCEPT)]
    source: Annotated[str | None, Field(default=None, max_length=256)]
    confidence: Annotated[float, Field(default=1.0, ge=0.0, le=1.0)]
    metadata: Annotated[dict, Field(default_factory=dict)]

    @field_validator("metadata")
    @classmethod
    def _metadata_size(cls, v: dict) -> dict:
        """Bound serialized metadata at MAX_METADATA_SIZE bytes."""
        if len(json.dumps(v)) > MAX_METADATA_SIZE:
            raise ValueError(f"metadata must be <= {MAX_METADATA_SIZE} bytes")
        return v

    @field_validator("embedding")
    @classmethod
    def _embedding_finite(cls, v: list[float]) -> list[float]:
        """Reject NaN/inf embedding components (cosine distance undefined)."""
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
    hermes_session_id: Annotated[str | None, Field(default=None, max_length=128)]

    @field_validator("metadata")
    @classmethod
    def _metadata_size(cls, v: dict) -> dict:
        """Bound serialized metadata at MAX_METADATA_SIZE bytes."""
        if len(json.dumps(v)) > MAX_METADATA_SIZE:
            raise ValueError(f"metadata must be <= {MAX_METADATA_SIZE} bytes")
        return v


class EnsureConversationRequest(BaseModel):
    """Idempotent conversation for a Hermes session (NapMem Phase 2a)."""

    hermes_session_id: Annotated[str, Field(min_length=1, max_length=128)]
    title: Annotated[str | None, Field(default=None, max_length=256)]
    source: Annotated[str, Field(default="cli", max_length=64)]
    metadata: Annotated[dict, Field(default_factory=dict)]

    @field_validator("metadata")
    @classmethod
    def _metadata_size(cls, v: dict) -> dict:
        """Bound serialized metadata at MAX_METADATA_SIZE bytes."""
        if len(json.dumps(v)) > MAX_METADATA_SIZE:
            raise ValueError(f"metadata must be <= {MAX_METADATA_SIZE} bytes")
        return v


class ToolFunctionCall(BaseModel):
    """OpenAI-style function payload inside a tool call."""

    name: Annotated[str, Field(..., max_length=128)]
    arguments: Annotated[str, Field(default="{}", max_length=65536)]


class ToolCall(BaseModel):
    """Structured tool call entry on assistant messages."""

    id: Annotated[str, Field(..., max_length=128)]
    type: Annotated[str, Field(default="function", pattern=r"^function$")]
    function: ToolFunctionCall


class AppendMessageRequest(BaseModel):
    """Append a message to an existing conversation."""

    role: Annotated[str, Field(..., pattern=r"^(user|assistant|system|tool)$")]
    content: Annotated[str | None, Field(default=None, max_length=1048576)]
    tool_call_id: Annotated[str | None, Field(default=None, max_length=128)]
    tool_name: Annotated[str | None, Field(default=None, max_length=128)]
    tool_calls: Annotated[list[ToolCall] | None, Field(default=None, max_length=50)]
    token_count: Annotated[int | None, Field(default=None, ge=0)]
    reasoning: Annotated[str | None, Field(default=None, max_length=1048576)]
    metadata: Annotated[dict, Field(default_factory=dict)]

    @field_validator("metadata")
    @classmethod
    def _metadata_size(cls, v: dict) -> dict:
        """Bound serialized metadata at MAX_METADATA_SIZE bytes."""
        if len(json.dumps(v)) > MAX_METADATA_SIZE:
            raise ValueError(f"metadata must be <= {MAX_METADATA_SIZE} bytes")
        return v


class AttachmentUpload(BaseModel):
    """Upload a binary attachment to a message."""

    content_type: Annotated[str, Field(..., max_length=128)]
    filename: Annotated[str | None, Field(default=None, max_length=256)]
    data: Annotated[bytes, Field(...)]  # base64-encoded in JSON
    size_bytes: Annotated[int, Field(..., ge=1, le=MAX_ATTACHMENT_SIZE)]

    @field_validator("data", mode="before")
    @classmethod
    def _decode_base64(cls, v: object) -> object:
        # pydantic maps JSON str -> bytes via utf-8, not base64; decode here
        """Decode base64 payloads explicitly — pydantic maps JSON str->bytes via
        utf-8, which is never what an attachment upload means.
        """
        if isinstance(v, str):
            try:
                return base64.b64decode(v, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise ValueError("data must be valid base64") from exc
        return v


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


def parse_uuid(value: str, *, field: str = "id") -> uuid.UUID:
    """Parse a path/body UUID or raise 422 with the offending field name."""
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid UUID for {field}",
        ) from exc


def guard_sensitive_text(text: str | None, *, field: str = "text") -> str | None:
    """Apply SAGE_PII_POLICY before persisting user/agent content."""
    if text is None or SAGE_PII_POLICY == PiiPolicy.OFF:
        return text
    try:
        return guard_text(text, field=field, policy=SAGE_PII_POLICY)
    except PiiRejectionError as exc:
        logger.warning("PII rejected on %s: %s", field, exc)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc


def guard_sensitive_json(value: object, *, field: str = "metadata") -> object:
    """Apply SAGE_PII_POLICY to JSON-like metadata before persistence."""
    if SAGE_PII_POLICY == PiiPolicy.OFF:
        return value
    try:
        return guard_json(value, field=field, policy=SAGE_PII_POLICY)
    except PiiRejectionError as exc:
        logger.warning("PII rejected on %s: %s", field, exc)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc


def guard_sensitive_attachment(
    data: bytes,
    *,
    field: str,
    content_type: str,
    filename: str | None = None,
) -> None:
    """Apply PII/secret scan to attachment metadata and scannable payloads."""
    if filename is not None:
        guard_sensitive_text(filename, field=f"{field}.filename")
    guard_sensitive_text(content_type, field=f"{field}.content_type")
    if SAGE_PII_POLICY == PiiPolicy.OFF:
        return
    try:
        scan_attachment(data, field=field, content_type=content_type, policy=SAGE_PII_POLICY)
    except PiiRejectionError as exc:
        logger.warning("Attachment rejected on %s: %s", field, exc)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc


def _similarity_score(distance: float) -> float:
    # pgvector cosine distance is in [0, 2] for normalized vectors
    """Map pgvector cosine distance to a [0,1] similarity (1 - distance,
    clamped at 0). Clients floor on this value (PREFETCH_SIMILARITY_FLOOR).
    """
    return max(0.0, 1.0 - distance)


def _validate_search_embedding(embedding: list[float]) -> None:
    """Shared guard for search endpoints (prefetch uses /memory/context)."""
    if not any(embedding) or not all(math.isfinite(v) for v in embedding):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="embedding must be finite and non-zero (cosine distance undefined)",
        )


EMBED_VERIFY_MIN_COSINE = 0.85
_store_embedder = None


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    """Cosine similarity for normalized or unnormalized 384-d vectors."""
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def _get_store_embedder():
    """Lazy-load MiniLM for optional store-path verification (R3-S2)."""
    global _store_embedder
    if _store_embedder is None:
        from hermes_ingest import EmbeddingGenerator  # ponytail: heavy dep; opt-in only

        _store_embedder = EmbeddingGenerator()
    return _store_embedder


def _resolve_store_embedding(text: str, client_embedding: list[float]) -> list[float]:
    """Return embedding to persist. Optional server re-embed or verify."""
    if os.getenv("SAGE_REEMBED_ON_STORE", "off").strip().lower() == "on":
        return _get_store_embedder().generate(text)
    if os.getenv("SAGE_VERIFY_STORE_EMBEDDINGS", "off").strip().lower() == "on":
        server_embedding = _get_store_embedder().generate(text)
        if _cosine_similarity(client_embedding, server_embedding) < EMBED_VERIFY_MIN_COSINE:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="embedding does not match text",
            )
    return client_embedding


async def _tune_hnsw_ef_search(conn: asyncpg.Connection, top_k: int) -> None:
    """Raise hnsw.ef_search for this transaction so recall holds when top_k
    approaches or exceeds the pgvector default (40). Transaction-local so it
    never leaks onto a pooled connection (Fable review M-3)."""
    ef_search = max(top_k * 2, 40)
    await conn.execute("SELECT set_config('hnsw.ef_search', $1, true)", str(ef_search))


def _search_hit(row: asyncpg.Record) -> dict:
    """Shape one facts row into the legacy search-hit dict (distance+score)."""
    dist = float(row["distance"])
    return {
        "fact_id": str(row["id"]),
        "text": row["text"],
        "distance": dist,
        "score": _similarity_score(dist),
        "fact_type": row["fact_type"],
        "source": row["source"],
    }


# ── Hybrid retrieval (NapMem Phase 1) ──────────────────────────────────────

RRF_K = 60  # standard reciprocal-rank-fusion constant; same value the NapMem paper uses


def _hybrid_enabled() -> bool:
    # Read per call (not at import) so ops can flip the flag without a code
    # change and tests can monkeypatch the env.
    """SAGE_HYBRID_SEARCH flag, read per request so ops can flip it without
    a restart and tests can monkeypatch the env.
    """
    return os.getenv("SAGE_HYBRID_SEARCH", "off").strip().lower() == "on"


def _exclude_legacy() -> bool:
    """Phase 2c: exclude legacy agent_memory turn blobs from default retrieval.

    Explicit fact_type='agent_memory' requests still return them."""
    return os.getenv("SAGE_EXCLUDE_LEGACY", "off").strip().lower() == "on"


def _fact_conditions(fact_type, params: list) -> str:
    """Shared WHERE tail for both retrieval arms (requires schema 10)."""
    conds = ["f.status = 'active'"]
    if fact_type:
        params.append(fact_type.value)
        conds.append(f"f.fact_type = ${len(params)}")
    elif _exclude_legacy():
        conds.append("f.fact_type <> 'agent_memory'")
    return " AND ".join(conds)


async def _vector_rows(
    conn: asyncpg.Connection,
    embedding: list[float],
    fact_type,
    limit: int,
) -> list[dict]:
    """Vector arm: pgvector cosine top-N as plain dicts (distance None if non-finite)."""
    params: list = [embedding]
    query = (
        "SELECT f.id, f.text, fe.embedding <=> $1 AS distance,\n"
        "       f.fact_type, f.source\n"
        "FROM facts f\n"
        "JOIN fact_embeddings_384 fe ON f.id = fe.fact_id\n"
    )
    query += "WHERE " + _fact_conditions(fact_type, params) + "\n"
    params.append(limit)
    query += "ORDER BY fe.embedding <=> $1\n"
    query += "LIMIT $" + str(len(params)) + "\n"
    rows = await conn.fetch(query, *params)
    return [
        {
            "id": str(r["id"]),
            "text": r["text"],
            # zero-norm stored vectors also yield NaN; JSON has no NaN
            "distance": float(r["distance"]) if math.isfinite(r["distance"]) else None,
            "fact_type": r["fact_type"],
            "source": r["source"],
        }
        for r in rows
    ]


async def _keyword_rows(
    conn: asyncpg.Connection,
    query_text: str,
    fact_type,
    limit: int,
) -> list[dict]:
    """Keyword arm: Postgres FTS over facts.text_tsv, ranked by ts_rank.

    websearch_to_tsquery never raises on user input (unlike to_tsquery)."""
    params: list = [query_text]
    query = (
        "WITH q AS (SELECT websearch_to_tsquery('english', $1) AS tsq)\n"
        "SELECT f.id, f.text, f.fact_type, f.source\n"
        "FROM facts f, q\n"
        "WHERE f.text_tsv @@ q.tsq\n"
    )
    query += "AND " + _fact_conditions(fact_type, params) + "\n"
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
            "distance": None,  # keyword-only hit; no vector distance
            "fact_type": r["fact_type"],
            "source": r["source"],
        }
        for r in rows
    ]


def _rrf_merge(vector_rows: list[dict], keyword_rows: list[dict], top_k: int) -> list[dict]:
    """Reciprocal-rank fusion over two ranked arms. Pure function (unit-tested).

    Rank-only fusion — cosine distance and ts_rank live on incomparable scales,
    so no score normalization or weights. When an id appears in both arms, the
    distance-bearing (vector) row is kept so callers can compute a score."""
    scores: dict[str, float] = {}
    best: dict[str, dict] = {}
    for rows in (vector_rows, keyword_rows):
        for i, row in enumerate(rows):
            rid = row["id"]
            scores[rid] = scores.get(rid, 0.0) + 1.0 / (RRF_K + i + 1)
            if rid not in best or (
                best[rid].get("distance") is None and row.get("distance") is not None
            ):
                best[rid] = row
    ranked = sorted(scores, key=scores.get, reverse=True)
    return [best[rid] for rid in ranked[:top_k]]


def _hybrid_pool_k(top_k: int) -> int:
    # Deeper per-arm pool fuses better; cap respects the top_k <= 50 contract.
    """Per-arm candidate pool for RRF: deeper than top_k fuses better;
    capped at 50 to respect the API's top_k contract.
    """
    return min(top_k * 4, 50)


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
    2. Split into prefix (first 16 chars) + secret (remaining)
    3. Query verify_api_key(prefix) via SECURITY DEFINER
    4. App-layer Argon2id verification against stored hash
    5. Return profile_id on success

    Raises HTTPException(401) on any failure.
    """
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing bearer token")

    # Fast-reject before the (expensive) Argon2 verify if this IP has flooded
    # failed attempts — bounds password-hashing CPU without penalizing legit
    # clients, which never fail and so never enter this window (M-1).
    await check_auth_failures(request)

    token = auth[7:].strip()
    try:
        return await verify_bearer_token(
            await get_pool(),
            token,
            prefix_len=API_KEY_PREFIX_LEN,
        )
    except AuthenticationError:
        await _record_auth_failure(request)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid API key")


# ── Rate Limiting (in-memory, per-key with TTL eviction) ─────────────────────
# NOTE: state is per-process. SAGE_WORKERS>1 without SAGE_RATE_LIMIT_BACKEND is
# rejected at startup (see config block); for multi-replica deployments back this
# with Redis/Postgres for a shared limit (Fable review M-2).

_rate_limit_windows: dict[str, deque[float]] = {}
_rate_limit_lock = asyncio.Lock()
_STALE_SWEEP_INTERVAL = 256  # sweep idle keys every N admits, not every request
_admit_counter = 0


def _expire(window: deque[float], now: float) -> None:
    """Drop timestamps older than the 60s window. O(k) in expired entries."""
    cutoff = now - 60.0
    while window and window[0] < cutoff:
        window.popleft()  # O(1) vs list.pop(0) O(n)


def _maybe_sweep(now: float) -> None:
    """Amortized eviction of idle keys — runs every _STALE_SWEEP_INTERVAL admits,
    not on every request. Caller must hold _rate_limit_lock."""
    global _admit_counter
    _admit_counter += 1
    if _admit_counter % _STALE_SWEEP_INTERVAL == 0:
        stale_cutoff = now - 600.0
        for k in [k for k, w in _rate_limit_windows.items() if not w or w[-1] < stale_cutoff]:
            del _rate_limit_windows[k]


async def _check_limit(key: str, limit: int, *, detail: str) -> None:
    """O(1) sliding-window admit for `key`. Raises HTTPException(429) if exceeded."""
    now = time.time()
    async with _rate_limit_lock:
        window = _rate_limit_windows.setdefault(key, deque())
        _expire(window, now)
        if len(window) >= limit:
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=detail)
        window.append(now)
        _maybe_sweep(now)


async def check_rate_limit(profile_id: str) -> None:
    """Per-profile rate limit (post-auth). Raises HTTPException(429) if exceeded."""
    await _check_limit(f"pid:{profile_id}", SAGE_RATE_LIMIT_RPM, detail="Rate limit exceeded")


def _trusted_proxy_hosts() -> frozenset[str]:
    """Hosts allowed to supply X-Forwarded-For (default: local nginx only)."""
    raw = os.getenv("SAGE_TRUSTED_PROXY_IPS", "127.0.0.1,::1")
    return frozenset(part.strip() for part in raw.split(",") if part.strip())


def _client_ip(request: Request) -> str:
    """Client IP for auth-failure throttling. Honours proxy headers only from trusted proxies."""
    peer = request.client.host if request.client else ""
    if peer and peer not in _trusted_proxy_hosts():
        return peer
    forwarded = request.headers.get("x-forwarded-for") or request.headers.get("x-real-ip")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return peer or "unknown"


async def check_auth_failures(request: Request) -> None:
    """Fast-reject BEFORE the Argon2 verify when a source IP has too many recent
    *failed* auth attempts, bounding password-hashing CPU under a bad-token flood.
    Read-only: successful requests never touch this window, so legitimate
    throughput is unaffected (Fable review M-1)."""
    ip = _client_ip(request)
    now = time.time()
    async with _rate_limit_lock:
        window = _rate_limit_windows.get(f"authfail:{ip}")
        if window is not None:
            _expire(window, now)
        if window and len(window) >= SAGE_AUTH_FAILURE_LIMIT:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many failed authentication attempts",
            )


async def _record_auth_failure(request: Request) -> None:
    """Record one failed auth for the source IP (60s window)."""
    ip = _client_ip(request)
    now = time.time()
    async with _rate_limit_lock:
        window = _rate_limit_windows.setdefault(f"authfail:{ip}", deque())
        _expire(window, now)
        window.append(now)
        _maybe_sweep(now)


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



@app.exception_handler(CheckViolationError)
async def check_violation_handler(request: Request, exc: CheckViolationError) -> JSONResponse:
    """Map Postgres CHECK violations to 422 with a safe, generic detail."""
    request_id = _request_id_ctx.get("-")
    logger.warning("Constraint violation request_id=%s", request_id)
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={"detail": "Invalid value violates database constraint", "request_id": request_id},
    )


@app.exception_handler(asyncpg.PostgresError)
async def postgres_error_handler(request: Request, exc: asyncpg.PostgresError) -> JSONResponse:
    """Catch-all Postgres error -> 500 without leaking SQL/DSN details."""
    request_id = _request_id_ctx.get("-")
    logger.warning("Database error request_id=%s", request_id)
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"detail": "Service unavailable", "request_id": request_id},
    )

# ── Middleware ───────────────────────────────────────────────────────────────

@app.middleware("http")
async def request_tracing(request: Request, call_next):
    """Add request_id to all logs and responses."""
    request_id = request.headers.get("X-Request-ID", str(uuid.uuid4())[:8])
    request.state.request_id = request_id
    token = _request_id_ctx.set(request_id)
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
    finally:
        _request_id_ctx.reset(token)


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


@app.get("/api/v1/stats")
async def get_stats(request: Request):
    """Per-profile store statistics.

    Originated as a WIP hotfix on the SAGE host (stash@{0}); landed properly
    with two fixes: the embeddings table is fact_embeddings_384 (the stash
    queried a nonexistent fact_embeddings), and storage is scoped to this
    profile's fact+message text bytes (not whole-database size).
    """
    profile_id = await authenticate(request)
    await check_rate_limit(profile_id)

    async with db_transaction(profile_id) as conn:
        # RLS already scopes rows to the profile; explicit predicates kept as
        # belt-and-braces against a future policy regression.
        fact_types = await conn.fetch(
            "SELECT fact_type, COUNT(*) AS count FROM facts WHERE profile_id = $1 GROUP BY fact_type",
            profile_id,
        )
        embeddings_count = await conn.fetchval(
            "SELECT COUNT(*) FROM fact_embeddings_384 fe "
            "JOIN facts f ON fe.fact_id = f.id WHERE f.profile_id = $1",
            profile_id,
        )
        conversations_count = await conn.fetchval(
            "SELECT COUNT(*) FROM conversations WHERE profile_id = $1", profile_id
        )
        messages_count = await conn.fetchval(
            "SELECT COUNT(*) FROM messages WHERE profile_id = $1", profile_id
        )
        text_bytes = await conn.fetchval(
            """
            SELECT COALESCE(SUM(octet_length(text)), 0)::bigint
            FROM facts WHERE profile_id = $1
            """,
            profile_id,
        ) + await conn.fetchval(
            """
            SELECT COALESCE(SUM(octet_length(content)), 0)::bigint
            FROM messages WHERE profile_id = $1
            """,
            profile_id,
        )
        embedding_bytes = int(embeddings_count) * EMBEDDING_DIM * 4
        attachment_bytes = await conn.fetchval(
            """
            SELECT COALESCE(SUM(octet_length(ma.data)), 0)::bigint
            FROM message_attachments ma
            JOIN messages m ON m.id = ma.message_id
            WHERE m.profile_id = $1
            """,
            profile_id,
        )
        profile_bytes = text_bytes + embedding_bytes + attachment_bytes

    by_type = {row["fact_type"]: row["count"] for row in fact_types}
    return {
        "profile_id": str(profile_id),
        "facts": {"total": sum(by_type.values()), "by_type": by_type},
        "embeddings": embeddings_count,
        "conversations": conversations_count,
        "messages": messages_count,
        "profile_storage_bytes": profile_bytes,
        "profile_storage_breakdown": {
            "text_bytes": text_bytes,
            "embedding_bytes": embedding_bytes,
            "attachment_bytes": attachment_bytes,
        },
        "server_version": "2.0.0",
    }


# ── Upper pyramid (NapMem Phase 3): profile doc + topic tracks ─────────────

@app.get("/api/v1/profile/doc")
async def get_profile_doc(request: Request):
    """The always-injected global user summary, maintained by the worker."""
    profile_id = await authenticate(request)
    await check_rate_limit(profile_id)
    async with db_transaction(profile_id) as conn:
        row = await conn.fetchrow(
            "SELECT profile_doc, profile_doc_updated_at FROM profiles WHERE id = $1",
            profile_id,
        )
    return {
        "profile_doc": row["profile_doc"] if row else "",
        "updated_at": row["profile_doc_updated_at"].isoformat()
        if row and row["profile_doc_updated_at"] else None,
    }


@app.get("/api/v1/topics")
async def list_topics(request: Request):
    """Active topic tracks, summaries only (the cheap listing)."""
    profile_id = await authenticate(request)
    await check_rate_limit(profile_id)
    async with db_transaction(profile_id) as conn:
        rows = await conn.fetch(
            "SELECT id, title, summary, updated_at FROM topic_tracks "
            "WHERE profile_id = $1 AND status = 'active' ORDER BY updated_at DESC",
            profile_id,
        )
    return {
        "topics": [
            {
                "id": str(r["id"]),
                "title": r["title"],
                "summary": r["summary"],
                "updated_at": r["updated_at"].isoformat(),
            }
            for r in rows
        ]
    }


@app.get("/api/v1/topics/{topic_id}")
async def get_topic(request: Request, topic_id: str):
    """One track's full narrative + supporting record ids (downward link)."""
    profile_id = await authenticate(request)
    await check_rate_limit(profile_id)
    tid = parse_uuid(topic_id, field="topic_id")
    async with db_transaction(profile_id) as conn:
        row = await conn.fetchrow(
            "SELECT id, title, summary, narrative, record_ids, status, updated_at "
            "FROM topic_tracks WHERE id = $1 AND profile_id = $2",
            tid, profile_id,
        )
    if row is None:  # RLS makes other-tenant rows look missing — correct
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="topic not found")
    return {
        "id": str(row["id"]),
        "title": row["title"],
        "summary": row["summary"],
        "narrative": row["narrative"],
        "record_ids": [str(x) for x in (row["record_ids"] or [])],
        "status": row["status"],
        "updated_at": row["updated_at"].isoformat(),
    }


# ── Memory Endpoints ───────────────────────────────────────────────────────

@app.post("/api/v1/memory/search")
async def memory_search(request: Request, req: SearchRequest):
    """Semantic search across fact embeddings with optional fact_type filter."""
    profile_id = await authenticate(request)
    await check_rate_limit(profile_id)
    if req.embedding is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="embedding required (384-dim vector)",
        )
    _validate_search_embedding(req.embedding)
    hybrid = _hybrid_enabled() and bool(req.query)
    pool_k = _hybrid_pool_k(req.top_k) if hybrid else req.top_k
    async with db_transaction(profile_id) as conn:
        await _tune_hnsw_ef_search(conn, pool_k)
        vec_rows = await _vector_rows(conn, req.embedding, req.fact_type, pool_k)
        kw_rows = (
            await _keyword_rows(conn, req.query, req.fact_type, pool_k) if hybrid else []
        )

    merged = _rrf_merge(vec_rows, kw_rows, req.top_k) if hybrid else vec_rows
    return {
        "results": [
            {
                "id": m["id"],
                "text": m["text"],
                "distance": m["distance"],
                # score is None for keyword-only hits (no vector distance) —
                # clients treat None as "keep" (exact-term evidence)
                "score": _similarity_score(m["distance"]) if m["distance"] is not None else None,
                "fact_type": m["fact_type"],
                "source": m["source"],
            }
            for m in merged
        ]
    }


@app.post("/api/v1/memory/store")
async def memory_store(request: Request, req: StoreRequest):
    """Store a single fact with its embedding.

    Deduplicates via (profile_id, text_hash). On conflict, updates
    metadata and confidence but preserves original created_at.

    Returns: {fact_id: UUID}
    """
    profile_id = await authenticate(request)
    await check_rate_limit(profile_id)

    text = guard_sensitive_text(req.text, field="text")
    metadata = guard_sensitive_json(req.metadata, field="metadata")
    text_hash = hashlib.sha256(text.lower().strip().encode()).hexdigest()
    fact_id = uuid.uuid4()
    store_embedding = _resolve_store_embedding(text, req.embedding)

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
               OR facts.metadata IS DISTINCT FROM EXCLUDED.metadata
            """,
            fact_id, profile_id, req.fact_type.value, text, text_hash,
            req.source, req.confidence, json.dumps(metadata),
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
            actual_fact_id, profile_id, store_embedding, EMBEDDING_MODEL,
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
<<<<<<< HEAD
    for chunk_start in range(0, len(req.facts), BATCH_STORE_CHUNK):
        chunk = req.facts[chunk_start:chunk_start + BATCH_STORE_CHUNK]
        async with db_transaction(profile_id) as conn:
            for fact_req in chunk:
                text = guard_sensitive_text(fact_req.text, field="text")
                metadata = guard_sensitive_json(fact_req.metadata, field="metadata")
                text_hash = hashlib.sha256(text.lower().strip().encode()).hexdigest()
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
                       OR facts.metadata IS DISTINCT FROM EXCLUDED.metadata
                    """,
                    fact_id, profile_id, fact_req.fact_type.value, text, text_hash,
                    fact_req.source, fact_req.confidence, json.dumps(metadata),
                )
=======
    for fact_req in req.facts:
        text = guard_sensitive_text(fact_req.text, field="text")
        metadata = guard_sensitive_json(fact_req.metadata, field="metadata")
        text_hash = hashlib.sha256(text.lower().strip().encode()).hexdigest()
        fact_id = uuid.uuid4()
        store_embedding = _resolve_store_embedding(text, fact_req.embedding)

        async with db_transaction(profile_id) as conn:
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
                   OR facts.metadata IS DISTINCT FROM EXCLUDED.metadata
                """,
                fact_id, profile_id, fact_req.fact_type.value, text, text_hash,
                fact_req.source, fact_req.confidence, json.dumps(metadata),
            )
>>>>>>> origin/main

                row = await conn.fetchrow(
                    "SELECT id FROM facts WHERE profile_id = $1 AND text_hash = $2",
                    profile_id, text_hash,
                )
                actual_fact_id = row["id"]

<<<<<<< HEAD
                await conn.execute(
                    """
                    INSERT INTO fact_embeddings_384 (fact_id, profile_id, embedding, model_version)
                    VALUES ($1, $2, $3, $4)
                    ON CONFLICT (fact_id, profile_id) DO UPDATE SET
                        embedding = EXCLUDED.embedding,
                        model_version = EXCLUDED.model_version,
                        updated_at = NOW()
                    """,
                    actual_fact_id, profile_id, fact_req.embedding, EMBEDDING_MODEL,
                )

                results.append({"fact_id": str(actual_fact_id), "status": "stored"})
=======
            await conn.execute(
                """
                INSERT INTO fact_embeddings_384 (fact_id, profile_id, embedding, model_version)
                VALUES ($1, $2, $3, $4)
                ON CONFLICT (fact_id, profile_id) DO UPDATE SET
                    embedding = EXCLUDED.embedding,
                    model_version = EXCLUDED.model_version,
                    updated_at = NOW()
                """,
                actual_fact_id, profile_id, store_embedding, EMBEDDING_MODEL,
            )

        results.append({"fact_id": str(actual_fact_id), "status": "stored"})
>>>>>>> origin/main

    return {"stored": len(results), "facts": results}


@app.get("/api/v1/memory/retrieve/{fact_id}")
async def memory_retrieve(request: Request, fact_id: str):
    """Retrieve a single fact by UUID."""
    profile_id = await authenticate(request)
    await check_rate_limit(profile_id)

    try:
        fid = parse_uuid(fact_id, field="fact_id")
    except HTTPException:
        raise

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
        "status": row.get("status", "active"),
        "superseded_by": str(row["superseded_by"]) if row.get("superseded_by") else None,
        "source_message_ids": [str(x) for x in (row.get("source_message_ids") or [])],
        "created_at": row["created_at"].isoformat() if row["created_at"] else None,
    }


@app.delete("/api/v1/memory/facts/{fact_id}")
async def memory_delete(request: Request, fact_id: str):
    """Delete a fact and its embedding (cascade via FK)."""
    profile_id = await authenticate(request)
    await check_rate_limit(profile_id)

    fid = parse_uuid(fact_id, field="fact_id")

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
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="embedding required (384-dim vector)",
        )
    _validate_search_embedding(req.embedding)

    conversation_uuid = (
        parse_uuid(req.conversation_id, field="conversation_id")
        if req.conversation_id is not None
        else None
    )

    hybrid = _hybrid_enabled() and bool(req.query)
    pool_k = _hybrid_pool_k(req.top_k) if hybrid else req.top_k
    async with db_transaction(profile_id) as conn:
        await _tune_hnsw_ef_search(conn, pool_k)
        vec_rows = await _vector_rows(conn, req.embedding, None, pool_k)
        kw_rows = (
            await _keyword_rows(conn, req.query, None, pool_k) if hybrid else []
        )

        # Recent messages (last 20). Scoped to one conversation when the caller
        # supplies conversation_id; otherwise the profile's global recency (M-4).
        if conversation_uuid is not None:
            msg_rows = await conn.fetch(
                """
                SELECT m.id, m.role, m.content, m.sequence_number, m.created_at,
                       c.hermes_session_id
                FROM messages m
                JOIN conversations c ON m.conversation_id = c.id
                WHERE m.profile_id = $1 AND m.conversation_id = $2
                ORDER BY m.created_at DESC
                LIMIT 20
                """,
                profile_id, conversation_uuid,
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
                LIMIT 20
                """,
                profile_id,
            )

    fact_items = _rrf_merge(vec_rows, kw_rows, req.top_k) if hybrid else vec_rows
    return {
        "facts": [
            {
                "fact_id": m["id"],
                "text": m["text"],
                "distance": m["distance"],
                "score": _similarity_score(m["distance"]) if m["distance"] is not None else None,
                "fact_type": m["fact_type"],
                "source": m["source"],
            }
            for m in fact_items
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

    fact_uuid = parse_uuid(req.fact_id, field="fact_id") if req.fact_id else None
    query = guard_sensitive_text(req.query, field="query")
    expected = guard_sensitive_text(req.expected_result, field="expected_result")
    actual = guard_sensitive_text(req.actual_result, field="actual_result")
    notes = guard_sensitive_text(req.notes, field="notes")

    async with db_transaction(profile_id) as conn:
        await conn.execute(
            """
            INSERT INTO feedback (profile_id, fact_id, query, expected_result, actual_result, rating, notes)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
            """,
            profile_id,
            fact_uuid,
            query, expected, actual, req.rating, notes,
        )

    return {"status": "feedback recorded"}


# ── Episodic Endpoints ─────────────────────────────────────────────────────

@app.post("/api/v1/conversations")
async def create_conversation(request: Request, req: CreateConversationRequest):
    """Create a new conversation."""
    profile_id = await authenticate(request)
    await check_rate_limit(profile_id)

    conv_id = uuid.uuid4()
    title = guard_sensitive_text(req.title, field="title")
    source = guard_sensitive_text(req.source, field="source")
    metadata = guard_sensitive_json(req.metadata, field="metadata")
    hermes_id = guard_sensitive_text(req.hermes_session_id, field="hermes_session_id") if req.hermes_session_id else None
    async with db_transaction(profile_id) as conn:
        await conn.execute(
            """
            INSERT INTO conversations (id, profile_id, title, source, metadata, hermes_session_id)
            VALUES ($1, $2, $3, $4, $5, $6)
            """,
            conv_id, profile_id, title, source, json.dumps(metadata), hermes_id,
        )

    return {"conversation_id": str(conv_id)}


@app.post("/api/v1/conversations/ensure")
async def ensure_conversation(request: Request, req: EnsureConversationRequest):
    """Create or return the conversation for a Hermes session id."""
    profile_id = await authenticate(request)
    await check_rate_limit(profile_id)

    title = guard_sensitive_text(req.title, field="title")
    source = guard_sensitive_text(req.source, field="source")
    metadata = guard_sensitive_json(req.metadata, field="metadata")
    hermes_id = guard_sensitive_text(req.hermes_session_id, field="hermes_session_id")
    async with db_transaction(profile_id) as conn:
        conv_id = await conn.fetchval(
            """
            INSERT INTO conversations (id, profile_id, hermes_session_id, title, source, metadata)
            VALUES ($1, $2, $3, $4, $5, $6)
            ON CONFLICT (hermes_session_id, profile_id) DO UPDATE SET
                updated_at = NOW(),
                title = COALESCE(EXCLUDED.title, conversations.title)
            RETURNING id
            """,
            uuid.uuid4(), profile_id, hermes_id, title, source, json.dumps(metadata),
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

    cid = parse_uuid(conversation_id, field="conversation_id")

    if limit < 1 or limit > 200:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="limit must be 1-200")
    if offset < 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="offset must be >= 0")

    async with db_transaction(profile_id) as conn:
        # Verify conversation exists and belongs to tenant
        conv = await conn.fetchrow(
            "SELECT id FROM conversations WHERE id = $1 AND profile_id = $2", cid, profile_id
        )
        if not conv:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")

        rows = await conn.fetch(
            """
            SELECT m.*
            FROM messages m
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

    cid = parse_uuid(conversation_id, field="conversation_id")
    content = guard_sensitive_text(req.content, field="content")
    reasoning = guard_sensitive_text(req.reasoning, field="reasoning")
    tool_call_id = guard_sensitive_text(req.tool_call_id, field="tool_call_id")
    tool_name = guard_sensitive_text(req.tool_name, field="tool_name")
    tool_calls = (
        guard_sensitive_json(
            [tc.model_dump() for tc in req.tool_calls],
            field="tool_calls",
        )
        if req.tool_calls
        else None
    )
    metadata = guard_sensitive_json(req.metadata, field="metadata")

    async with db_transaction(profile_id) as conn:
        conv = await conn.fetchrow(
            "SELECT id FROM conversations WHERE id = $1 FOR UPDATE",
            cid,
        )
        if not conv:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")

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
            msg_id, cid, profile_id, seq, req.role, content,
            tool_call_id, tool_name,
            json.dumps(tool_calls) if tool_calls else None,
            req.token_count, reasoning, json.dumps(metadata),
        )

    return {"message_id": str(msg_id), "sequence_number": seq}


@app.post("/api/v1/conversations/{conversation_id}/messages/{message_id}/attachments")
async def upload_attachment(
    request: Request,
    conversation_id: str,
    message_id: str,
    req: AttachmentUpload,
):
    """Upload a binary attachment to a message."""
    profile_id = await authenticate(request)
    await check_rate_limit(profile_id)

    cid = parse_uuid(conversation_id, field="conversation_id")
    mid = parse_uuid(message_id, field="message_id")

    if len(req.data) > MAX_ATTACHMENT_SIZE:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="Attachment too large")
    if req.size_bytes != len(req.data):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="size_bytes must match data length",
        )
    if req.content_type not in ALLOWED_ATTACHMENT_TYPES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"content_type not allowed: {req.content_type}",
        )

    guard_sensitive_attachment(
        req.data,
        field="attachment",
        content_type=req.content_type,
        filename=req.filename,
    )

    sha = hashlib.sha256(req.data).hexdigest()
    att_id = uuid.uuid4()

    async with db_transaction(profile_id) as conn:
        msg = await conn.fetchrow(
            """
            SELECT id FROM messages
            WHERE id = $1 AND conversation_id = $2 AND profile_id = $3::uuid
            """,
            mid,
            cid,
            profile_id,
        )
        if not msg:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found")

        await conn.execute(
            """
            INSERT INTO message_attachments (id, message_id, profile_id, content_type, filename,
                                             size_bytes, sha256, data)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
            """,
            att_id, mid, profile_id, req.content_type, req.filename,
            len(req.data), sha, req.data,
        )

    return {"attachment_id": str(att_id), "sha256": sha}
