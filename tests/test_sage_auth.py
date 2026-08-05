"""Unit tests for API key authentication."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from argon2 import PasswordHasher

from sage_auth import AuthenticationError, clear_verify_cache, verify_bearer_token

_ph = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4)


@pytest.fixture(autouse=True)
def _clear_cache():
    clear_verify_cache()
    yield
    clear_verify_cache()


def _mock_pool(row: dict | None) -> MagicMock:
    pool = MagicMock()
    conn = AsyncMock()
    pool.acquire.return_value.__aenter__.return_value = conn
    conn.fetchrow.return_value = row
    return pool


@pytest.mark.asyncio
async def test_invalid_secret_raises():
    api_key = "a" * 16 + "secretpart"
    pool = _mock_pool({
        "profile_id": "00000000-0000-4000-8000-000000000001",
        "api_key_hash": _ph.hash(api_key),
    })
    with pytest.raises(AuthenticationError):
        await verify_bearer_token(pool, api_key + "wrong", prefix_len=16)


@pytest.mark.asyncio
async def test_missing_prefix_runs_decoy_path():
    pool = _mock_pool(None)
    with pytest.raises(AuthenticationError):
        await verify_bearer_token(pool, "x" * 32, prefix_len=16)


@pytest.mark.asyncio
async def test_valid_token_returns_profile_id():
    api_key = "b" * 16 + "validsecret"
    profile_id = "00000000-0000-4000-8000-000000000099"
    pool = _mock_pool({
        "profile_id": profile_id,
        "api_key_hash": _ph.hash(api_key),
    })
    got = await verify_bearer_token(pool, api_key, prefix_len=16)
    assert got == profile_id


@pytest.mark.asyncio
async def test_second_verify_hits_cache():
    api_key = "c" * 16 + "cachedsecret"
    profile_id = "00000000-0000-4000-8000-000000000077"
    pool = _mock_pool({
        "profile_id": profile_id,
        "api_key_hash": _ph.hash(api_key),
    })
    assert await verify_bearer_token(pool, api_key, prefix_len=16) == profile_id
    pool.acquire.return_value.__aenter__.return_value.fetchrow.reset_mock()
    assert await verify_bearer_token(pool, api_key, prefix_len=16) == profile_id
    pool.acquire.return_value.__aenter__.return_value.fetchrow.assert_not_called()


@pytest.mark.asyncio
async def test_session_token_bypasses_db():
    from sage_auth import mint_session_token

    pid = "00000000-0000-4000-8000-000000000055"
    token, _ = mint_session_token(pid, ttl_s=60)
    pool = _mock_pool(None)
    assert await verify_bearer_token(pool, token, prefix_len=16) == pid
    pool.acquire.assert_not_called()


def test_self_check_runs():
    import sage_auth

    assert sage_auth._DECOY_HASH.startswith("$argon2")
