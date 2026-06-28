"""Shared helpers for validation gates."""
from __future__ import annotations

import os
import uuid

import asyncpg

DSN = os.getenv("SAGE_DSN", "postgresql://sage_app@localhost/sage")
BASE_URL = os.getenv("SAGE_BASE_URL", "http://127.0.0.1:8744")


async def set_profile(conn: asyncpg.Connection, profile_id: uuid.UUID | str) -> None:
    await conn.execute(
        "SELECT set_config('app.current_profile_id', $1, true)",
        str(profile_id),
    )


async def tenant_conn(dsn: str = DSN) -> asyncpg.Connection:
    return await asyncpg.connect(dsn=dsn)
