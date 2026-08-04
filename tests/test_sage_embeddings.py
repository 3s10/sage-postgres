"""R9: embedding boundary guards."""
from __future__ import annotations

import math

import pytest
from fastapi import HTTPException

from sage_embeddings import (
    cosine_similarity,
    resolve_store_embedding,
    validate_search_embedding,
)


def test_validate_rejects_zero_vector():
    with pytest.raises(HTTPException) as exc:
        validate_search_embedding([0.0] * 384)
    assert exc.value.status_code == 400
    assert "non-zero" in exc.value.detail


def test_validate_rejects_none_component():
    bad = [1.0] + [None] + [0.0] * 382  # type: ignore[list-item]
    with pytest.raises(HTTPException) as exc:
        validate_search_embedding(bad)
    assert exc.value.status_code == 422
    assert "finite" in exc.value.detail


def test_validate_rejects_wrong_length():
    with pytest.raises(HTTPException) as exc:
        validate_search_embedding([0.1] * 10)
    assert exc.value.status_code == 422


def test_validate_accepts_unit_vector():
    v = [1.0] + [0.0] * 383
    validate_search_embedding(v)


def test_cosine_similarity_identical():
    v = [1.0, 0.0] + [0.0] * 382
    assert cosine_similarity(v, v) == pytest.approx(1.0)


def test_validate_rejects_overflow_magnitude():
    with pytest.raises(HTTPException) as exc:
        validate_search_embedding([1e200] + [0.0] * 383)
    assert exc.value.status_code == 422


def test_resolve_rejects_non_finite_similarity(monkeypatch):
    """Components that pass length but produce non-finite cosine are rejected."""
    monkeypatch.setenv("SAGE_VERIFY_STORE_EMBEDDINGS", "on")

    class FakeEmbedder:
        def generate(self, _text):
            return [1.0] + [0.0] * 383

    monkeypatch.setattr("sage_embeddings._get_store_embedder", lambda: FakeEmbedder())
    # Orthogonal vectors → sim=0, not inf; patch cosine to return inf to test guard.
    monkeypatch.setattr("sage_embeddings.cosine_similarity", lambda _a, _b: float("inf"))
    client = [0.0, 1.0] + [0.0] * 382
    with pytest.raises(HTTPException) as exc:
        resolve_store_embedding("hello", client)
    assert exc.value.status_code == 400
    assert "does not match" in exc.value.detail


def test_resolve_verify_uses_finite_check(monkeypatch):
    monkeypatch.setenv("SAGE_VERIFY_STORE_EMBEDDINGS", "on")

    class FakeEmbedder:
        def generate(self, _text):
            return [1.0] + [0.0] * 383

    monkeypatch.setattr("sage_embeddings._get_store_embedder", lambda: FakeEmbedder())
    client = [0.0, 1.0] + [0.0] * 382
    with pytest.raises(HTTPException):
        resolve_store_embedding("hello", client)
    assert math.isfinite(cosine_similarity(client, [1.0] + [0.0] * 383))
