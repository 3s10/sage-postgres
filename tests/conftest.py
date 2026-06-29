"""Shared fixtures for pytest suite."""
from __future__ import annotations

import asyncio
import os
import secrets
import uuid

import asyncpg
import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient

DSN = os.environ.get("SAGE_TEST_DSN", os.environ.get("SAGE_DSN", "postgresql://sage_app@localhost/sage"))
SCHEMA_DSN = os.environ.get("SAGE_SCHEMA_DSN")
_ph = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4)


async def _seed_api_key() -> dict[str, str]:
    conn = await asyncpg.connect(SCHEMA_DSN)
    try:
        profile_id = uuid.uuid4()
        api_key = secrets.token_hex(32)
        prefix = api_key[:16]
        key_hash = _ph.hash(api_key)
        await conn.fetchval(
            "SELECT create_sage_profile($1, $2, $3, $4)",
            profile_id,
            "pytest-session",
            prefix,
            key_hash,
        )
        return {"Authorization": f"Bearer {api_key}"}
    finally:
        await conn.close()


@pytest.fixture(scope="session")
def auth_headers():
    if os.environ.get("SAGE_TEST_DSN") is None:
        pytest.skip("requires SAGE_TEST_DSN")
    if SCHEMA_DSN is None:
        pytest.skip("requires SAGE_SCHEMA_DSN")
    return asyncio.run(_seed_api_key())


@pytest.fixture
def profile_id():
    return str(uuid.uuid4())


@pytest.fixture
def profile_a():
    return str(uuid.uuid4())


@pytest.fixture
def profile_b():
    return str(uuid.uuid4())


@pytest.fixture(scope="session")
async def pg_pool():
    pool = await asyncpg.create_pool(DSN, min_size=1, max_size=5)
    yield pool
    await pool.close()


@pytest.fixture
async def pg_conn(pg_pool):
    async with pg_pool.acquire() as conn:
        yield conn


@pytest.fixture
def client():
    from sage_mcp_server import app
    with TestClient(app) as c:
        yield c
