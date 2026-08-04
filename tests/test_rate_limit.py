"""R8-S4: shared rate limit backends (memory + postgres)."""
from __future__ import annotations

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
