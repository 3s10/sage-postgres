"""Benchmark auth verify path with and without cache."""
import asyncio
import os
import secrets
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import asyncpg
from argon2 import PasswordHasher

DSN = os.environ.get("SAGE_DSN", "postgresql://sage_app@localhost/sage")
ITERATIONS = int(os.environ.get("BENCH_AUTH_ITERATIONS", "200"))


async def main() -> None:
    """Measure verify_bearer_token latency cold (Argon2 every call) vs warm
    (auth cache), printing per-pass timings. Seeds a throwaway key first.
    """
    ph = PasswordHasher()
    token = "sk_" + secrets.token_urlsafe(32)
    prefix = token[:8]
    hashed = ph.hash(token)
    profile_id = "11111111-1111-1111-1111-111111111111"

    conn = await asyncpg.connect(DSN)
    await conn.execute("DELETE FROM api_keys WHERE key_prefix = $1", prefix)
    await conn.execute(
        "INSERT INTO api_keys (profile_id, key_prefix, api_key_hash) VALUES ($1, $2, $3)",
        profile_id, prefix, hashed,
    )
    await conn.close()

    # Import after DB seeding
    import sage_mcp_server as srv
    from fastapi import Request
    from starlette.datastructures import Headers

    req = Request({"type": "http", "headers": Headers({"authorization": f"Bearer {token}"}).raw})

    # Cold (uncached) pass
    srv._auth_cache.clear()
    t0 = time.perf_counter()
    for _ in range(ITERATIONS):
        await srv.authenticate(req)
    cold_ms = (time.perf_counter() - t0) * 1000 / ITERATIONS

    # Warm (cached) pass
    t0 = time.perf_counter()
    for _ in range(ITERATIONS):
        await srv.authenticate(req)
    warm_ms = (time.perf_counter() - t0) * 1000 / ITERATIONS

    print(f"auth_cold_ms_per_call={cold_ms:.3f}")
    print(f"auth_warm_ms_per_call={warm_ms:.3f}")
    assert warm_ms < cold_ms, "cached auth must be faster than uncached"


if __name__ == "__main__":
    asyncio.run(main())
