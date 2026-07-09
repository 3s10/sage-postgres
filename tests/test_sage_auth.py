"""Unit tests for API key authentication."""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from argon2 import PasswordHasher

from sage_auth import AuthenticationError, verify_bearer_token

_ph = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4)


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


def test_self_check_runs():
    # sage_auth __main__ self-check is synchronous; ensure module import is clean.
    import sage_auth

    assert sage_auth._DECOY_HASH.startswith("$argon2")
