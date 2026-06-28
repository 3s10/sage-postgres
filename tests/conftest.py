"""Shared fixtures for pytest suite."""
import os
import uuid

import asyncpg
import pytest
from fastapi.testclient import TestClient

DSN = os.environ.get("SAGE_TEST_DSN", os.environ.get("SAGE_DSN", "postgresql://sage_app@localhost/sage"))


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
