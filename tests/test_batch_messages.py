"""Unit tests for batch message append (no live DB)."""
from __future__ import annotations

import os

import pytest
from pydantic import ValidationError
from unittest.mock import AsyncMock

os.environ.setdefault("SAGE_DSN", "postgresql://sage_app@localhost/sage")

from sage_mcp_server import BatchAppendMessagesRequest  # noqa: E402


def test_batch_request_requires_one_to_twenty():
    with pytest.raises(ValidationError):
        BatchAppendMessagesRequest(messages=[])
    ok = BatchAppendMessagesRequest(
        messages=[{"role": "user", "content": "hi"}, {"role": "assistant", "content": "yo"}]
    )
    assert len(ok.messages) == 2
    with pytest.raises(ValidationError):
        BatchAppendMessagesRequest(
            messages=[{"role": "user", "content": f"m{i}"} for i in range(21)]
        )


@pytest.mark.asyncio
async def test_batch_endpoint_charges_rate_limit_per_message(monkeypatch):
    """Council #75-C1: a 20-message batch must not bypass the per-message RPM."""
    import sage_mcp_server as srv

    charged = []

    async def fake_check(profile_id, *, weight=1):
        charged.append((profile_id, weight))

    monkeypatch.setattr(srv, "check_rate_limit", fake_check)
    monkeypatch.setattr(
        srv,
        "authenticate",
        AsyncMock(return_value="00000000-0000-4000-8000-c10000000001"),
    )
    monkeypatch.setattr(srv, "parse_uuid", lambda v, field: v)
    monkeypatch.setattr(
        srv, "db_transaction", lambda profile_id: _mock_conn_cm()
    )

    req = BatchAppendMessagesRequest(
        messages=[{"role": "user", "content": f"m{i}"} for i in range(20)]
    )
    from fastapi import Request

    await srv.append_messages_batch(Request({"type": "http"}), "conv-1", req)
    assert charged == [("00000000-0000-4000-8000-c10000000001", 20)]


class _null_async_cm:
    async def __aenter__(self):
        return None

    async def __aexit__(self, *exc):
        return False


class _mock_conn_cm:
    """Context manager yielding a fake asyncpg connection with async methods."""

    async def __aenter__(self):
        conn = AsyncMock()
        conn.fetchrow.return_value = {"next_seq": 1}
        conn.execute.return_value = None
        return conn

    async def __aexit__(self, *exc):
        return False
