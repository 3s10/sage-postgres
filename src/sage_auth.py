"""API key authentication — isolated from HTTP routing."""
from __future__ import annotations

import asyncpg
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_ph = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4, hash_len=32, salt_len=16)

# Fixed decoy hash verified on a prefix miss so a missing prefix costs the same
# Argon2 work as a wrong secret — removes the timing oracle that reveals whether
# a profile with a given prefix exists (Fable review M-1).
_DECOY_HASH = _ph.hash("sage-decoy-secret-do-not-use")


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
        # Constant-workload path: run a verify against the decoy so a prefix miss
        # takes comparable time to a wrong secret (no prefix-existence timing oracle).
        try:
            _ph.verify(_DECOY_HASH, token)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            pass
        raise AuthenticationError("invalid api key")

    profile_id = str(row["profile_id"])
    stored_hash = row["api_key_hash"]
    del row
    try:
        _ph.verify(stored_hash, token)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        raise AuthenticationError("invalid api key") from None
    finally:
        del stored_hash
    # ponytail: hash still crosses boundary until pg_argon2 or sidecar auth exists (T2 ceiling)

    return profile_id


if __name__ == "__main__":
    import asyncio
    from unittest.mock import AsyncMock, MagicMock

    async def _self_check() -> None:
        """Smoke test with a mocked pool: an invalid hash must raise
        AuthenticationError, never leak past verify.
        """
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
