"""NapMem Phase 1: RRF fusion unit tests + hybrid search integration.

Unit tests are pure (no DB). Integration tests reuse the conftest fixtures and
skip without SAGE_TEST_DSN, like the rest of the suite.
"""
from __future__ import annotations

import os
import uuid

import pytest

os.environ.setdefault("SAGE_DSN", "postgresql://sage_app@localhost/sage")

# R7-C5: fusion now lives in sage_retrieval. The integration tests below still
# need the server (they drive it through TestClient), so the SAGE_DSN default
# above stays — but the unit tests in TestRrfMerge no longer depend on it.
from sage_retrieval import rrf_merge as _rrf_merge  # noqa: E402


def _row(rid: str, distance: float | None = None) -> dict:
    return {
        "id": rid,
        "text": f"text-{rid}",
        "distance": distance,
        "fact_type": "concept",
        "source": "test",
    }


class TestRrfMerge:
    def test_both_arms_outranks_single_arm(self):
        # "b" is rank 2 in both arms; "a"/"c" are rank 1 in one arm each.
        # RRF: b = 1/62 + 1/62 > a = 1/61 → b must win.
        vector = [_row("a", 0.1), _row("b", 0.2)]
        keyword = [_row("c"), _row("b")]
        merged = _rrf_merge(vector, keyword, top_k=3)
        assert merged[0]["id"] == "b"
        assert {m["id"] for m in merged} == {"a", "b", "c"}

    def test_respects_top_k(self):
        vector = [_row(str(i), 0.1 * i) for i in range(10)]
        assert len(_rrf_merge(vector, [], top_k=3)) == 3

    def test_empty_arms(self):
        assert _rrf_merge([], [], top_k=5) == []

    def test_prefers_distance_bearing_row_for_duplicates(self):
        # Same id in both arms: the vector row (with distance) must be kept so
        # the endpoint can compute a score.
        vector = [_row("x", 0.3)]
        keyword = [_row("x")]
        merged = _rrf_merge(vector, keyword, top_k=5)
        assert merged[0]["distance"] == 0.3

        # Order-independent: keyword arm first, still keeps the distance row.
        merged = _rrf_merge(keyword, vector, top_k=5)
        assert merged[0]["distance"] == 0.3

    def test_keyword_only_rows_survive_with_none_distance(self):
        merged = _rrf_merge([_row("a", 0.1)], [_row("k")], top_k=5)
        by_id = {m["id"]: m for m in merged}
        assert by_id["k"]["distance"] is None


# ── Integration (requires SAGE_TEST_DSN / SAGE_SCHEMA_DSN; skips otherwise) ──

DISTINCTIVE = "PCA9685"


def _embedding(axis: int) -> list[float]:
    vec = [0.0] * 384
    vec[axis] = 1.0
    return vec


@pytest.fixture
def seeded_keyword_fact(client, auth_headers):
    """Six decoys near the probe axis + one keyword-bearing fact orthogonal to it.

    Vector-only top-5 must be all decoys; only FTS can surface the target."""
    marker = uuid.uuid4().hex[:8]
    for i in range(6):
        resp = client.post(
            "/api/v1/memory/store",
            headers=auth_headers,
            json={
                "text": f"decoy fact {marker} number {i}",
                "embedding": _embedding(0),
                "fact_type": "concept",
            },
        )
        assert resp.status_code == 200, resp.text
    resp = client.post(
        "/api/v1/memory/store",
        headers=auth_headers,
        json={
            "text": f"{DISTINCTIVE} servo driver runs a few percent fast {marker}",
            "embedding": _embedding(383),
            "fact_type": "concept",
        },
    )
    assert resp.status_code == 200, resp.text
    return marker


def _search(client, auth_headers, query: str | None):
    body = {"embedding": _embedding(0), "top_k": 5}
    if query is not None:
        body["query"] = query
    resp = client.post("/api/v1/memory/search", headers=auth_headers, json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()["results"]

def test_vector_only_misses_keyword_fact(client, auth_headers, seeded_keyword_fact, monkeypatch):
    monkeypatch.setenv("SAGE_HYBRID_SEARCH", "off")
    texts = [r["text"] for r in _search(client, auth_headers, DISTINCTIVE)]
    assert not any(DISTINCTIVE in t for t in texts)


def test_hybrid_finds_keyword_fact(client, auth_headers, seeded_keyword_fact, monkeypatch):
    monkeypatch.setenv("SAGE_HYBRID_SEARCH", "on")
    results = _search(client, auth_headers, DISTINCTIVE)
    hits = [r for r in results if DISTINCTIVE in r["text"]]
    assert hits, "hybrid search should surface the keyword-bearing fact"
    # Keyword-only hit carries no vector distance → score is None
    assert hits[0]["score"] is None or isinstance(hits[0]["score"], float)


def test_flag_off_response_shape_unchanged_plus_score(client, auth_headers, seeded_keyword_fact, monkeypatch):
    monkeypatch.setenv("SAGE_HYBRID_SEARCH", "off")
    results = _search(client, auth_headers, None)
    assert results
    for r in results:
        assert set(r) == {"id", "text", "distance", "score", "fact_type", "source"}
        if r["distance"] is not None:
            assert r["score"] == pytest.approx(max(0.0, 1.0 - r["distance"]))


def test_hybrid_ignored_without_query(client, auth_headers, seeded_keyword_fact, monkeypatch):
    monkeypatch.setenv("SAGE_HYBRID_SEARCH", "on")
    texts = [r["text"] for r in _search(client, auth_headers, None)]
    assert not any(DISTINCTIVE in t for t in texts)
