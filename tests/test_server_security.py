"""Security tests for sage_mcp_server."""
import base64
import os

import asyncpg
import pytest
from starlette.requests import Request

from sage_mcp_server import ALLOWED_ATTACHMENT_TYPES, _client_ip


def test_client_ip_uses_rightmost_xff_from_trusted_proxy():
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": [(b"x-forwarded-for", b"203.0.113.10, 198.51.100.5")],
        "client": ("127.0.0.1", 12345),
    }
    req = Request(scope)
    assert _client_ip(req) == "198.51.100.5"


def test_client_ip_direct_when_not_loopback():
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": [],
        "client": ("198.51.100.5", 12345),
    }
    req = Request(scope)
    assert _client_ip(req) == "198.51.100.5"


def test_binary_attachment_types_not_allowed():
    """Adversarial review H3: text-like MIME only until scanning exists."""
    assert "image/png" not in ALLOWED_ATTACHMENT_TYPES
    assert "application/pdf" not in ALLOWED_ATTACHMENT_TYPES


@pytest.mark.skipif(os.environ.get("SAGE_TEST_DSN") is None, reason="requires live DB")
def test_invalid_fact_type_returns_422(client, auth_headers):
    response = client.post("/api/v1/memory/store", headers=auth_headers, json={
        "text": "safe text",
        "embedding": [0.0] * 384,
        "fact_type": "not_a_real_type",
    })
    assert response.status_code == 422
    assert "fact_type" in response.json()["detail"][0].get("loc", [])


@pytest.mark.skipif(os.environ.get("SAGE_TEST_DSN") is None, reason="requires live DB")
def test_attachment_content_type_allowlist(client, auth_headers):
    response = client.post(
        "/api/v1/conversations/00000000-0000-4000-8000-000000000001/messages/"
        "00000000-0000-4000-8000-000000000002/attachments",
        headers=auth_headers,
        json={
            "content_type": "application/x-executable",
            "data": base64.b64encode(b"hi").decode(),
            "size_bytes": 2,
        },
    )
    assert response.status_code == 422


@pytest.mark.skipif(os.environ.get("SAGE_TEST_DSN") is None, reason="requires live DB")
def test_sql_injection_fact_type_literal_blocked(client, auth_headers):
    response = client.post("/api/v1/memory/search", headers=auth_headers, json={
        "fact_type": "concept' UNION SELECT * FROM profiles --",
        "embedding": [0.0] * 384,
        "top_k": 5,
    })
    assert response.status_code == 422
    assert "fact_type" in response.json()["detail"][0].get("loc", [])


@pytest.mark.skipif(os.environ.get("SAGE_TEST_DSN") is None, reason="requires live DB")
def test_pii_reject_returns_422(client, auth_headers):
    response = client.post("/api/v1/memory/store", headers=auth_headers, json={
        "text": "my ssn is 078-05-1120",
        "embedding": [0.0] * 384,
        "fact_type": "concept",
    })
    assert response.status_code == 422


@pytest.mark.skipif(os.environ.get("SAGE_TEST_DSN") is None, reason="requires live DB")
def test_pydantic_validation_error_not_swallowed(client, auth_headers):
    response = client.post("/api/v1/memory/store", headers=auth_headers, json={
        "text": "safe text",
        "embedding": [0.0] * 5,
        "fact_type": "concept",
    })
    assert response.status_code == 422


@pytest.mark.skipif(os.environ.get("SAGE_TEST_DSN") is None, reason="requires live DB")
def test_no_api_key_prefix_logged(caplog, client):
    with caplog.at_level("WARNING", logger="sage"):
        client.post("/api/v1/memory/search", headers={"Authorization": "Bearer notavalidkey"}, json={
            "embedding": [0.0] * 384,
            "top_k": 5,
        })
    for line in caplog.text.splitlines():
        assert "notavalidkey" not in line


@pytest.mark.skipif(os.environ.get("SAGE_TEST_DSN") is None, reason="requires live DB")
def test_metadata_size_limit_enforced(client, auth_headers):
    response = client.post("/api/v1/memory/store", headers=auth_headers, json={
        "text": "x",
        "embedding": [0.0] * 384,
        "fact_type": "concept",
        "metadata": {"k": "x" * 70000},
    })
    assert response.status_code == 422


@pytest.mark.skipif(os.environ.get("SAGE_TEST_DSN") is None, reason="requires live DB")
def test_batch_size_limit_enforced(client, auth_headers):
    response = client.post("/api/v1/memory/batch_store", headers=auth_headers, json={
        "facts": [{"text": "x", "embedding": [0.0] * 384, "fact_type": "concept"}] * 101,
    })
    assert response.status_code == 422


@pytest.mark.skipif(os.environ.get("SAGE_TEST_DSN") is None, reason="requires live DB")
def test_reasoning_size_limit_enforced(client, auth_headers):
    conv = client.post(
        "/api/v1/conversations",
        headers=auth_headers,
        json={"title": "t", "source": "test"},
    )
    assert conv.status_code == 200
    conv_id = conv.json()["conversation_id"]
    response = client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        headers=auth_headers,
        json={"role": "assistant", "content": "ok", "reasoning": "x" * (1048576 + 1)},
    )
    assert response.status_code == 422


@pytest.mark.skipif(os.environ.get("SAGE_TEST_DSN") is None, reason="requires live DB")
def test_zero_embedding_rejected_on_context(client, auth_headers):
    response = client.post("/api/v1/memory/context", headers=auth_headers, json={
        "embedding": [0.0] * 384,
        "top_k": 5,
    })
    assert response.status_code == 400
    assert "non-zero" in response.json()["detail"]


@pytest.mark.skipif(os.environ.get("SAGE_TEST_DSN") is None, reason="requires live DB")
def test_memory_context_marks_content_untrusted(client, auth_headers):
    response = client.post("/api/v1/memory/context", headers=auth_headers, json={
        "embedding": [0.1] + [0.0] * 383,
        "top_k": 5,
    })
    assert response.status_code == 200
    trust = response.json()["content_trust"]
    assert trust["facts"] == "stored_untrusted"
    assert trust["messages"] == "stored_untrusted"


@pytest.mark.skipif(os.environ.get("SAGE_TEST_DSN") is None, reason="requires live DB")
def test_db_error_does_not_leak_sql(client, auth_headers):
    from unittest.mock import AsyncMock, MagicMock, patch
    import sage_mcp_server

    bad_conn = MagicMock()
    bad_tr = MagicMock()
    bad_tr.start = AsyncMock(return_value=None)
    bad_tr.commit = AsyncMock(return_value=None)
    bad_tr.rollback = AsyncMock(return_value=None)
    bad_conn.transaction.return_value = bad_tr
    bad_conn.execute = AsyncMock(return_value="")
    bad_conn.fetch.side_effect = asyncpg.PostgresError("SELECT * FROM secrets")

    class _AcquireCtx:
        def __init__(self, conn):
            self._conn = conn

        async def __aenter__(self):
            return self._conn

        async def __aexit__(self, *args):
            return None

    bad_pool = MagicMock()
    bad_pool.acquire.side_effect = lambda: _AcquireCtx(bad_conn)

    old_pool = sage_mcp_server._pool
    sage_mcp_server._pool = bad_pool
    try:
        with patch(
            "sage_mcp_server.verify_bearer_token",
            new=AsyncMock(return_value="00000000-0000-4000-8000-000000000099"),
        ):
            response = client.post(
                "/api/v1/memory/search",
                headers=auth_headers,
                json={"embedding": [0.0] * 383 + [1.0], "top_k": 5},
            )
        assert response.status_code == 503
        assert "SELECT" not in response.text
        assert "secrets" not in response.text
        assert response.json()["request_id"] != "-"
    finally:
        sage_mcp_server._pool = old_pool
