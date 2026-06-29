"""API key authentication — isolated from HTTP routing."""
from __future__ import annotations

import asyncpg
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_ph = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4, hash_len=32, salt_len=16)


class AuthenticationError(Exception):
    """Invalid or missing API key."""


async def verify_bearer_token(
    pool: asyncpg.Pool,
    token: str,
    *,
    prefix_len: int,
) -> str:
    """Return profile_id if token is valid. Raises AuthenticationError otherwise."""
    if len(token) <= prefix_len:
        raise AuthenticationError("token too short")

    prefix = token[:prefix_len]
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT profile_id, api_key_hash FROM verify_api_key($1)",
            prefix,
        )
    if row is None:
        raise AuthenticationError("invalid api key")

    stored_hash = row["api_key_hash"]
    try:
        _ph.verify(stored_hash, token)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        raise AuthenticationError("invalid api key") from None
    # ponytail: hash still crosses boundary until pg_argon2 or sidecar auth exists (T2 ceiling)

    return str(row["profile_id"])


if __name__ == "__main__":
    import asyncio
    from unittest.mock import AsyncMock, MagicMock

    async def _self_check() -> None:
        pool = MagicMock()
        conn = AsyncMock()
        pool.acquire.return_value.__aenter__.return_value = conn
        conn.fetchrow.return_value = {
            "profile_id": "00000000-0000-4000-8000-000000000001",
            "api_key_hash": "$argon2id$v=19$m=65536,t=3,p=4$AAAAAAAAAAAAAAAAAAAAAA$invalid",
        }
        try:
            await verify_bearer_token(pool, "prefix_secretpart", prefix_len=6)
            raise AssertionError("expected AuthenticationError")
        except AuthenticationError:
            pass

    asyncio.run(_self_check())
    print("sage_auth self-check OK")
