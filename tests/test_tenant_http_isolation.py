"""HTTP-layer cross-tenant isolation tests (require live Postgres + schema owner DSN)."""
from __future__ import annotations

import asyncio
import os
import secrets
import uuid

import asyncpg
import pytest
from argon2 import PasswordHasher

DSN = os.environ.get("SAGE_TEST_DSN", os.environ.get("SAGE_DSN"))
SCHEMA_DSN = os.environ.get("SAGE_SCHEMA_DSN")
EMBEDDING = [0.1] * 384  # non-zero: store path rejects all-zero vectors (R9)
_ph = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4)


async def _seed_tenant_pair() -> dict:
    conn = await asyncpg.connect(SCHEMA_DSN)
    tenants: dict[str, dict[str, str]] = {}
    try:
        for label in ("a", "b"):
            profile_id = uuid.uuid4()
            api_key = secrets.token_hex(32)
            prefix = api_key[:16]
            key_hash = _ph.hash(api_key)
            await conn.fetchval(
                "SELECT create_sage_profile($1, $2, $3, $4)",
                profile_id,
                f"http-idor-{label}",
                prefix,
                key_hash,
            )
            tenants[label] = {"id": str(profile_id), "key": api_key}
        return tenants
    finally:
        await conn.close()


@pytest.fixture(scope="module")
def tenant_pair():
    if DSN is None:
        pytest.skip("requires SAGE_TEST_DSN")
    if SCHEMA_DSN is None:
        pytest.skip("requires SAGE_SCHEMA_DSN")
    return asyncio.run(_seed_tenant_pair())


def _auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


@pytest.mark.skipif(DSN is None, reason="requires live DB")
def test_cross_tenant_fact_retrieve_blocked(client, tenant_pair):
    store = client.post(
        "/api/v1/memory/store",
        headers=_auth(tenant_pair["a"]["key"]),
        json={"text": "tenant-a-only", "embedding": EMBEDDING, "fact_type": "concept"},
    )
    assert store.status_code == 200
    fact_id = store.json()["fact_id"]

    blocked = client.get(
        f"/api/v1/memory/retrieve/{fact_id}",
        headers=_auth(tenant_pair["b"]["key"]),
    )
    assert blocked.status_code == 404


@pytest.mark.skipif(DSN is None, reason="requires live DB")
def test_cross_tenant_fact_delete_blocked(client, tenant_pair):
    store = client.post(
        "/api/v1/memory/store",
        headers=_auth(tenant_pair["a"]["key"]),
        json={"text": "tenant-a-delete-me", "embedding": EMBEDDING, "fact_type": "concept"},
    )
    assert store.status_code == 200
    fact_id = store.json()["fact_id"]

    blocked = client.delete(
        f"/api/v1/memory/facts/{fact_id}",
        headers=_auth(tenant_pair["b"]["key"]),
    )
    assert blocked.status_code == 404

    still_there = client.get(
        f"/api/v1/memory/retrieve/{fact_id}",
        headers=_auth(tenant_pair["a"]["key"]),
    )
    assert still_there.status_code == 200


@pytest.mark.skipif(DSN is None, reason="requires live DB")
def test_cross_tenant_conversation_message_blocked(client, tenant_pair):
    conv = client.post(
        "/api/v1/conversations",
        headers=_auth(tenant_pair["a"]["key"]),
        json={"title": "private", "source": "test"},
    )
    assert conv.status_code == 200
    conv_id = conv.json()["conversation_id"]

    blocked = client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        headers=_auth(tenant_pair["b"]["key"]),
        json={"role": "user", "content": "intruder"},
    )
    assert blocked.status_code == 404


def test_cross_tenant_get_messages_blocked(client, tenant_pair):
    conv = client.post(
        "/api/v1/conversations",
        headers=_auth(tenant_pair["a"]["key"]),
        json={"title": "private", "source": "test"},
    )
    assert conv.status_code == 200
    conv_id = conv.json()["conversation_id"]

    blocked = client.get(
        f"/api/v1/conversations/{conv_id}/messages",
        headers=_auth(tenant_pair["b"]["key"]),
    )
    assert blocked.status_code == 404


@pytest.mark.skipif(DSN is None, reason="requires live DB")
def test_metadata_pii_rejected_on_store(client, tenant_pair):
    response = client.post(
        "/api/v1/memory/store",
        headers=_auth(tenant_pair["a"]["key"]),
        json={
            "text": "harmless",
            "embedding": EMBEDDING,
            "fact_type": "concept",
            "metadata": {"ssn": "123-45-6789"},
        },
    )
    assert response.status_code == 422
