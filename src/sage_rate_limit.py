"""Shared rate limiting — in-memory (single process) or Postgres (multi-replica).

Set SAGE_RATE_LIMIT_BACKEND=postgres to share limits across uvicorn workers and
hosts. Default ``memory`` keeps the original deque implementation.

Sliding window: 60 seconds. Auth-failure throttling uses count-only checks
before Argon2; successful auth never records a hit.
"""
from __future__ import annotations

import asyncio
import time
from collections import deque

import asyncpg
from fastapi import HTTPException, status

from sage_config import SAGE_RATE_LIMIT_BACKEND

WINDOW_SECONDS = 60.0
_STALE_SWEEP_INTERVAL = 256

BACKEND = SAGE_RATE_LIMIT_BACKEND

_memory_windows: dict[str, deque[float]] = {}
_memory_lock = asyncio.Lock()
_admit_counter = 0


def _expire(window: deque[float], now: float) -> None:
    cutoff = now - WINDOW_SECONDS
    while window and window[0] < cutoff:
        window.popleft()


def _maybe_sweep_memory(now: float) -> None:
    global _admit_counter
    _admit_counter += 1
    if _admit_counter % _STALE_SWEEP_INTERVAL == 0:
        stale_cutoff = now - 600.0
        for k in [k for k, w in _memory_windows.items() if not w or w[-1] < stale_cutoff]:
            del _memory_windows[k]


async def _memory_count(key: str) -> int:
    now = time.time()
    async with _memory_lock:
        window = _memory_windows.get(key)
        if window is None:
            return 0
        _expire(window, now)
        return len(window)


async def _memory_check_and_admit(key: str, limit: int, *, detail: str, weight: int = 1) -> None:
    """Atomic check+admit under the process lock (R9: closes TOCTOU).

    ``weight`` charges multiple hits in one admission (batch endpoints).
    """
    now = time.time()
    async with _memory_lock:
        window = _memory_windows.setdefault(key, deque())
        _expire(window, now)
        if len(window) + weight > limit:
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=detail)
        for _ in range(weight):
            window.append(now)
        _maybe_sweep_memory(now)


async def _postgres_count(conn: asyncpg.Connection, key: str) -> int:
    return int(
        await conn.fetchval(
            """
            SELECT COUNT(*)::int FROM rate_limit_hits
            WHERE bucket_key = $1 AND hit_at >= NOW() - INTERVAL '60 seconds'
            """,
            key,
        )
        or 0
    )


async def _postgres_admit(conn: asyncpg.Connection, key: str, weight: int = 1) -> None:
    await conn.execute(
        """
        DELETE FROM rate_limit_hits
        WHERE bucket_key = $1 AND hit_at < NOW() - INTERVAL '60 seconds'
        """,
        key,
    )
    await conn.executemany(
        "INSERT INTO rate_limit_hits (bucket_key) VALUES ($1)",
        [(key,)] * weight,
    )


async def _postgres_check_and_admit(
    conn: asyncpg.Connection, key: str, limit: int, *, detail: str, weight: int = 1
) -> None:
    """Single-transaction check+insert (R9: closes TOCTOU under postgres backend)."""
    async with conn.transaction():
        await conn.execute(
            """
            DELETE FROM rate_limit_hits
            WHERE bucket_key = $1 AND hit_at < NOW() - INTERVAL '60 seconds'
            """,
            key,
        )
        admitted = await conn.fetchval(
            """
            INSERT INTO rate_limit_hits (bucket_key)
            SELECT $1
            WHERE (
                SELECT COUNT(*)::int FROM rate_limit_hits
                WHERE bucket_key = $1
                  AND hit_at >= NOW() - INTERVAL '60 seconds'
            ) + $3 <= $2
            RETURNING bucket_key
            """,
            key,
            limit,
            weight,
        )
        if admitted is None:
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=detail)
        if weight > 1:
            await conn.executemany(
                "INSERT INTO rate_limit_hits (bucket_key) VALUES ($1)",
                [(key,)] * (weight - 1),
            )


async def check_limit(
    key: str,
    limit: int,
    *,
    detail: str,
    pool: asyncpg.Pool | None = None,
) -> None:
    """Reject with 429 when ``limit`` hits occurred in the last 60s (check only)."""
    if BACKEND == "memory":
        if await _memory_count(key) >= limit:
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=detail)
        return
    if pool is None:
        raise RuntimeError("postgres rate limit backend requires a connection pool")
    async with pool.acquire() as conn:
        if await _postgres_count(conn, key) >= limit:
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=detail)


async def admit_hit(key: str, *, pool: asyncpg.Pool | None = None, weight: int = 1) -> None:
    """Record ``weight`` hits in the sliding window (after a failed auth, etc.)."""
    if BACKEND == "memory":
        now = time.time()
        async with _memory_lock:
            window = _memory_windows.setdefault(key, deque())
            _expire(window, now)
            for _ in range(weight):
                window.append(now)
            _maybe_sweep_memory(now)
        return
    if pool is None:
        raise RuntimeError("postgres rate limit backend requires a connection pool")
    async with pool.acquire() as conn:
        await _postgres_admit(conn, key, weight)


async def check_and_admit(
    key: str,
    limit: int,
    *,
    detail: str,
    pool: asyncpg.Pool | None = None,
    weight: int = 1,
) -> None:
    """Atomically check limit then record ``weight`` hits — per-profile throughput.

    ``weight`` lets a batch endpoint charge one admission per item so a
    single request cannot bypass the per-message rate limit (e.g. the
    batch message endpoint would otherwise be a 20x RPM bypass).
    """
    if BACKEND == "memory":
        await _memory_check_and_admit(key, limit, detail=detail, weight=weight)
        return
    if pool is None:
        raise RuntimeError("postgres rate limit backend requires a connection pool")
    async with pool.acquire() as conn:
        await _postgres_check_and_admit(conn, key, limit, detail=detail, weight=weight)
