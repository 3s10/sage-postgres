"""Embedding validation and optional store-path verification (R9).

Boundary guards reject invalid vectors with distinct 422/400 details before any
cosine math runs. Shared by /memory/search, /memory/context, and store paths.
"""
from __future__ import annotations

import math
import os

from fastapi import HTTPException, status

from sage_config import EMBEDDING_DIM, SAGE_ENV

EMBED_VERIFY_MIN_COSINE = 0.85
_store_embedder = None


def validate_search_embedding(embedding: list[float]) -> None:
    """Reject wrong-length, non-finite, null-component, or zero-magnitude vectors."""
    if len(embedding) != EMBEDDING_DIM:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"embedding must be {EMBEDDING_DIM}-dim",
        )
    mag_sq = 0.0
    for v in embedding:
        if not isinstance(v, (int, float)) or not math.isfinite(v):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="embedding components must be finite numbers",
            )
        sq = v * v
        if not math.isfinite(sq):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="embedding components must be finite numbers",
            )
        mag_sq += sq
    if mag_sq == 0.0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="embedding must be finite and non-zero (cosine distance undefined)",
        )


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """Cosine similarity for 384-d vectors. Returns 0.0 when either magnitude is zero."""
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def store_verify_enabled() -> bool:
    """True when store-path embedding verification is active (R3-S2)."""
    raw = os.getenv("SAGE_VERIFY_STORE_EMBEDDINGS", "").strip().lower()
    if raw == "on":
        return True
    if raw == "off":
        return False
    return SAGE_ENV == "production"


def _get_store_embedder():
    global _store_embedder
    if _store_embedder is None:
        from hermes_ingest import EmbeddingGenerator  # ponytail: heavy dep; opt-in only

        _store_embedder = EmbeddingGenerator()
    return _store_embedder


def resolve_store_embedding(text: str, client_embedding: list[float]) -> list[float]:
    """Return embedding to persist. Optional server re-embed or cosine verify."""
    if os.getenv("SAGE_REEMBED_ON_STORE", "off").strip().lower() == "on":
        return _get_store_embedder().generate(text)
    if store_verify_enabled():
        server_embedding = _get_store_embedder().generate(text)
        sim = cosine_similarity(client_embedding, server_embedding)
        if not math.isfinite(sim) or sim < EMBED_VERIFY_MIN_COSINE:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="embedding does not match text",
            )
    return client_embedding
