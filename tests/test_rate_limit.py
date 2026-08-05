"""R8-S4 / R9: shared rate limit backends (memory + postgres)."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from sage_rate_limit import BACKEND, _memory_count, check_and_admit, check_limit


@pytest.mark.asyncio
async def test_memory_backend_admits_under_limit(monkeypatch):
    monkeypatch.setattr("sage_rate_limit.BACKEND", "memory")
    await check_and_admit("test:1", 5, detail="over", pool=None)
    assert await _memory_count("test:1") == 1


@pytest.mark.asyncio
async def test_memory_backend_rejects_at_limit(monkeypatch):
    monkeypatch.setattr("sage_rate_limit.BACKEND", "memory")
    key = "test:2"
    for _ in range(3):
        await check_and_admit(key, 3, detail="over", pool=None)
    with pytest.raises(HTTPException) as exc:
        await check_and_admit(key, 3, detail="over", pool=None)
    assert exc.value.status_code == 429


@pytest.mark.asyncio
async def test_check_limit_does_not_record(monkeypatch):
    monkeypatch.setattr("sage_rate_limit.BACKEND", "memory")
    key = "test:3"
    await check_limit(key, 1, detail="over", pool=None)
    assert await _memory_count(key) == 0


@pytest.mark.asyncio
async def test_memory_check_and_admit_weight_charges_multiple(monkeypatch):
    """Council #75-C1: weight charges N hits in one admission (batch endpoints)."""
    monkeypatch.setattr("sage_rate_limit.BACKEND", "memory")
    key = "test:weight"
    await check_and_admit(key, 5, detail="over", pool=None, weight=4)
    assert await _memory_count(key) == 4


@pytest.mark.asyncio
async def test_memory_check_and_admit_weight_rejects_over_limit(monkeypatch):
    monkeypatch.setattr("sage_rate_limit.BACKEND", "memory")
    key = "test:weight2"
    await check_and_admit(key, 5, detail="over", pool=None, weight=3)
    with pytest.raises(HTTPException) as exc:
        await check_and_admit(key, 5, detail="over", pool=None, weight=3)
    assert exc.value.status_code == 429
    # Nothing admitted on the rejected call.
    assert await _memory_count(key) == 3


def _postgres_conn(*, fetchval_return):
    """Mock asyncpg connection; transaction() must not be AsyncMock (async-with)."""
    conn = MagicMock()
    tx = MagicMock()
    tx.__aenter__ = AsyncMock(return_value=None)
    tx.__aexit__ = AsyncMock(return_value=False)
    conn.transaction = MagicMock(return_value=tx)
    conn.execute = AsyncMock()
    conn.fetchval = AsyncMock(return_value=fetchval_return)
    return conn


@pytest.mark.asyncio
async def test_postgres_check_and_admit_atomic(monkeypatch):
    monkeypatch.setattr("sage_rate_limit.BACKEND", "postgres")
    conn = _postgres_conn(fetchval_return="pid:1")

    pool = MagicMock()
    pool.acquire.return_value.__aenter__ = AsyncMock(return_value=conn)
    pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)

    await check_and_admit("pid:1", 5, detail="over", pool=pool)
    assert conn.fetchval.await_count == 1


@pytest.mark.asyncio
async def test_postgres_check_and_admit_rejects_at_limit(monkeypatch):
    monkeypatch.setattr("sage_rate_limit.BACKEND", "postgres")
    conn = _postgres_conn(fetchval_return=None)

    pool = MagicMock()
    pool.acquire.return_value.__aenter__ = AsyncMock(return_value=conn)
    pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)

    with pytest.raises(HTTPException) as exc:
        await check_and_admit("pid:1", 1, detail="over", pool=pool)
    assert exc.value.status_code == 429
