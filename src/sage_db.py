"""Shared PostgreSQL tenant context helpers."""
from __future__ import annotations

from contextlib import asynccontextmanager

import asyncpg


async def set_tenant(conn: asyncpg.Connection, profile_id: str) -> None:
    """Set the RLS tenant GUC (app.current_profile_id) transaction-locally.
    
    Must run INSIDE a transaction — the third set_config arg makes it
    evaporate at commit/rollback so pooled connections never leak tenancy.
    """
    await conn.execute(
        "SELECT set_config('app.current_profile_id', $1, true)",
        str(profile_id),
    )


@asynccontextmanager
async def tenant_transaction(conn: asyncpg.Connection, profile_id: str):
    """Transaction with the tenant GUC set: the canonical way for scripts
    (ingest/migrate) to touch tenant tables. Commits on success, rolls
    back on any exception, always releases the transaction.
    """
    tr = conn.transaction()
    await tr.start()
    try:
        await set_tenant(conn, profile_id)
        yield conn
        await tr.commit()
    except Exception:
        await tr.rollback()
        raise
