"""R3-P4: batch_store commits in chunks of BATCH_STORE_CHUNK."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest


@pytest.mark.asyncio
async def test_batch_store_uses_multiple_transactions_for_large_batch():
    import sage_mcp_server as srv

    facts = [
        srv.StoreRequest(text=f"fact {i}", embedding=[float(i + 1)] + [0.1] * 383)
        for i in range(25)
    ]
    req = srv.BatchStoreRequest(facts=facts)
    request = MagicMock()

    txn_count = 0

    class FakeTxn:
        async def __aenter__(self):
            return AsyncMock()

        async def __aexit__(self, *args):
            return False

    def fake_db_transaction(_profile_id):
        nonlocal txn_count
        txn_count += 1
        return FakeTxn()

    with patch.object(srv, "authenticate", AsyncMock(return_value="pid")), \
         patch.object(srv, "check_rate_limit", AsyncMock()), \
         patch.object(srv, "db_transaction", fake_db_transaction), \
         patch.object(srv, "guard_sensitive_text", side_effect=lambda t, **k: t), \
         patch.object(srv, "guard_sensitive_json", side_effect=lambda m, **k: m):
        conn = AsyncMock()
        conn.execute = AsyncMock()
        conn.fetchrow = AsyncMock(return_value={"id": "00000000-0000-4000-8000-000000000001"})

        async def enter_txn(*_a, **_k):
            return conn

        FakeTxn.__aenter__ = enter_txn  # type: ignore[method-assign]

        await srv.memory_batch_store(request, req)

    assert txn_count == 2  # 25 facts / chunk size 20
