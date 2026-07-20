"""GET /api/v1/stats — auth required, per-profile counts, honest size label.

DB-gated like the rest of the suite (skips without SAGE_TEST_DSN)."""
from __future__ import annotations


def test_stats_requires_auth(client, auth_headers):
    resp = client.get("/api/v1/stats", headers={"Authorization": "Bearer notavalidkey"})
    assert resp.status_code == 401


def test_stats_shape_and_consistency(client, auth_headers):
    # Seed one fact so counts are non-trivial for this profile
    resp = client.post(
        "/api/v1/memory/store",
        headers=auth_headers,
        json={
            "text": "stats endpoint seed fact",
            "embedding": [1.0] + [0.0] * 383,
            "fact_type": "concept",
        },
    )
    assert resp.status_code == 200, resp.text

    resp = client.get("/api/v1/stats", headers=auth_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert set(data) == {
        "profile_id",
        "facts",
        "embeddings",
        "conversations",
        "messages",
        "profile_storage_bytes",
        "profile_storage_breakdown",
        "server_version",
    }
    assert data["facts"]["total"] == sum(data["facts"]["by_type"].values())
    assert data["facts"]["by_type"].get("concept", 0) >= 1
    breakdown = data["profile_storage_breakdown"]
    assert breakdown["text_bytes"] >= len("stats endpoint seed fact")
    assert breakdown["embedding_bytes"] == data["embeddings"] * 384 * 4
    assert data["profile_storage_bytes"] == sum(breakdown.values())
    # every stored fact has an embedding row
    assert data["embeddings"] == data["facts"]["total"]
