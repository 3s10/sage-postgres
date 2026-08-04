"""Optional server-side store embedding verify/re-embed (R3-S2)."""
from __future__ import annotations

import pytest
from fastapi import HTTPException


def test_cosine_similarity_identical():
    from sage_mcp_server import _cosine_similarity

    v = [1.0, 0.0] + [0.0] * 382
    assert _cosine_similarity(v, v) == pytest.approx(1.0)


def test_resolve_store_embedding_passthrough_by_default(monkeypatch):
    from sage_mcp_server import _resolve_store_embedding

    client = [0.5] + [0.0] * 383
    assert _resolve_store_embedding("hello", client) is client


def test_resolve_store_embedding_rejects_mismatch(monkeypatch):
    from sage_mcp_server import _resolve_store_embedding

    monkeypatch.setenv("SAGE_VERIFY_STORE_EMBEDDINGS", "on")
    server = [1.0] + [0.0] * 383
    client = [0.0, 1.0] + [0.0] * 382

    class FakeEmbedder:
        def generate(self, _text):
            return server

    monkeypatch.setattr("sage_mcp_server._get_store_embedder", lambda: FakeEmbedder())

    with pytest.raises(HTTPException) as exc:
        _resolve_store_embedding("hello", client)
    assert exc.value.status_code == 400


def test_store_verify_enabled_production_default(monkeypatch):
    from sage_mcp_server import _store_verify_enabled

    monkeypatch.delenv("SAGE_VERIFY_STORE_EMBEDDINGS", raising=False)
    monkeypatch.setattr("sage_mcp_server.SAGE_ENV", "production")
    assert _store_verify_enabled() is True

    monkeypatch.setenv("SAGE_VERIFY_STORE_EMBEDDINGS", "off")
    assert _store_verify_enabled() is False

    monkeypatch.setattr("sage_mcp_server.SAGE_ENV", "development")
    monkeypatch.delenv("SAGE_VERIFY_STORE_EMBEDDINGS", raising=False)
    assert _store_verify_enabled() is False


def test_resolve_store_embedding_reembed(monkeypatch):
    from sage_mcp_server import _resolve_store_embedding

    monkeypatch.setenv("SAGE_REEMBED_ON_STORE", "on")
    server = [0.2] + [0.0] * 383
    client = [1.0] + [0.0] * 383

    class FakeEmbedder:
        def generate(self, _text):
            return server

    monkeypatch.setattr("sage_mcp_server._get_store_embedder", lambda: FakeEmbedder())

    assert _resolve_store_embedding("hello", client) == server


def test_validate_search_embedding_rejects_zero_vector():
    """R8-S2: store paths must reject all-zero embeddings like search does."""
    from sage_mcp_server import _validate_search_embedding

    with pytest.raises(HTTPException) as exc:
        _validate_search_embedding([0.0] * 384)
    assert exc.value.status_code == 400
    assert "non-zero" in exc.value.detail

