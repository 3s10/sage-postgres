"""Shared PostgreSQL tenant context helpers."""
from __future__ import annotations

from contextlib import asynccontextmanager

import asyncpg


async def set_tenant(conn: asyncpg.Connection, profile_id: str) -> None:
    await conn.execute(
        "SELECT set_config('app.current_profile_id', $1, true)",
        str(profile_id),
    )


@asynccontextmanager
async def tenant_transaction(conn: asyncpg.Connection, profile_id: str):
    tr = conn.transaction()
    await tr.start()
    try:
        await set_tenant(conn, profile_id)
        yield conn
        await tr.commit()
    except Exception:
        await tr.rollback()
        raise
