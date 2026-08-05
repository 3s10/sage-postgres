"""API key authentication — isolated from HTTP routing.

Supports three verify paths, cheapest first:

1. HMAC session token (``sage1.…``) — no DB, no Argon2
2. In-process success cache of full API-key verifies — no Argon2
3. Argon2id verify against ``verify_api_key(prefix)`` — cold path
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
from base64 import urlsafe_b64decode, urlsafe_b64encode
from threading import Lock

import asyncpg
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_ph = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4, hash_len=32, salt_len=16)

# Fixed decoy hash verified on a prefix miss so a missing prefix costs the same
# Argon2 work as a wrong secret — removes the timing oracle that reveals whether
# a profile with a given prefix exists (Fable review M-1).
_DECOY_HASH = _ph.hash("sage-decoy-secret-do-not-use")

SESSION_PREFIX = "sage1."
DEFAULT_SESSION_TTL_S = 300
_VERIFY_CACHE_TTL_S = int(os.getenv("SAGE_AUTH_CACHE_TTL_S", "300"))
_VERIFY_CACHE_MAX = 4096

_verify_cache: dict[str, tuple[str, float]] = {}
_verify_cache_lock = Lock()

# Process-local HMAC secret when SAGE_SESSION_SECRET is unset (single-worker OK).
_ephemeral_session_secret = secrets.token_bytes(32)

if not os.getenv("SAGE_SESSION_SECRET", "").strip():
    # Multi-worker/multi-host deployments MUST share SAGE_SESSION_SECRET:
    # a token minted by worker A cannot be verified by worker B (Council
    # #76-C2). Single-worker setups are fine with the process-local secret.
    workers = os.getenv("SAGE_WORKERS", "1")
    try:
        multi_worker = int(workers) > 1
    except ValueError:
        multi_worker = False
    if multi_worker:
        import logging
        logging.getLogger(__name__).warning(
            "SAGE_SESSION_SECRET is unset with SAGE_WORKERS=%s — session tokens "
            "will not verify across workers. Set a shared secret, or clients "
            "fall back to Argon2 API-key auth on every request (slower, still correct).",
            workers,
        )


class AuthenticationError(Exception):
    """Invalid or missing API key / session token."""


def _session_secret() -> bytes:
    raw = os.getenv("SAGE_SESSION_SECRET", "").strip()
    if raw:
        return raw.encode("utf-8")
    return _ephemeral_session_secret


def session_ttl_s() -> int:
    raw = os.getenv("SAGE_SESSION_TTL_S", str(DEFAULT_SESSION_TTL_S))
    try:
        ttl = int(raw)
    except ValueError as exc:
        raise AuthenticationError("invalid SAGE_SESSION_TTL_S") from exc
    return max(30, min(ttl, 3600))


def _b64e(data: bytes) -> str:
    return urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64d(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return urlsafe_b64decode(data + pad)


def mint_session_token(profile_id: str, *, ttl_s: int | None = None) -> tuple[str, int]:
    """Return (token, expires_at_unix) for a verified profile."""
    ttl = session_ttl_s() if ttl_s is None else ttl_s
    exp = int(time.time()) + ttl
    payload = _b64e(json.dumps({"pid": profile_id, "exp": exp}, separators=(",", ":")).encode())
    sig = _b64e(hmac.new(_session_secret(), payload.encode("ascii"), hashlib.sha256).digest())
    return f"{SESSION_PREFIX}{payload}.{sig}", exp


def verify_session_token(token: str) -> str:
    """Return profile_id for a valid session token. Raises AuthenticationError."""
    if not token.startswith(SESSION_PREFIX):
        raise AuthenticationError("not a session token")
    body = token[len(SESSION_PREFIX) :]
    try:
        payload_b64, sig_b64 = body.split(".", 1)
    except ValueError as exc:
        raise AuthenticationError("malformed session token") from exc
    expected = hmac.new(_session_secret(), payload_b64.encode("ascii"), hashlib.sha256).digest()
    try:
        got = _b64d(sig_b64)
    except Exception as exc:
        raise AuthenticationError("malformed session token") from exc
    if not hmac.compare_digest(expected, got):
        raise AuthenticationError("invalid session token")
    try:
        payload = json.loads(_b64d(payload_b64))
        profile_id = str(payload["pid"])
        exp = int(payload["exp"])
    except Exception as exc:
        raise AuthenticationError("malformed session token") from exc
    if exp < int(time.time()):
        raise AuthenticationError("session token expired")
    return profile_id


def _token_cache_key(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _cache_get(token: str) -> str | None:
    if _VERIFY_CACHE_TTL_S <= 0:
        return None
    key = _token_cache_key(token)
    now = time.time()
    with _verify_cache_lock:
        row = _verify_cache.get(key)
        if row is None:
            return None
        profile_id, exp = row
        if exp < now:
            del _verify_cache[key]
            return None
        return profile_id


def _cache_put(token: str, profile_id: str) -> None:
    if _VERIFY_CACHE_TTL_S <= 0:
        return
    key = _token_cache_key(token)
    exp = time.time() + _VERIFY_CACHE_TTL_S
    with _verify_cache_lock:
        if len(_verify_cache) >= _VERIFY_CACHE_MAX:
            # Drop an arbitrary expired-or-oldest entry; bound memory.
            for stale_key, (_, stale_exp) in list(_verify_cache.items())[:64]:
                if stale_exp < time.time():
                    del _verify_cache[stale_key]
            if len(_verify_cache) >= _VERIFY_CACHE_MAX:
                _verify_cache.pop(next(iter(_verify_cache)))
        _verify_cache[key] = (profile_id, exp)


def clear_verify_cache() -> None:
    """Test helper."""
    with _verify_cache_lock:
        _verify_cache.clear()


async def verify_api_key(
    pool: asyncpg.Pool,
    token: str,
    *,
    prefix_len: int,
) -> str:
    """Argon2 API-key verify (no cache). Raises AuthenticationError."""
    if len(token) <= prefix_len:
        raise AuthenticationError("token too short")

    prefix = token[:prefix_len]
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT profile_id, api_key_hash FROM verify_api_key($1)",
            prefix,
        )
    if row is None:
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
    return profile_id


async def verify_bearer_token(
    pool: asyncpg.Pool,
    token: str,
    *,
    prefix_len: int,
) -> str:
    """Return profile_id if token is valid. Raises AuthenticationError otherwise.

    Order: session HMAC → verify cache → Argon2 API key.
    """
    if token.startswith(SESSION_PREFIX):
        return verify_session_token(token)

    cached = _cache_get(token)
    if cached is not None:
        return cached

    profile_id = await verify_api_key(pool, token, prefix_len=prefix_len)
    _cache_put(token, profile_id)
    return profile_id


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
        tok, exp = mint_session_token("00000000-0000-4000-8000-000000000001", ttl_s=60)
        assert verify_session_token(tok) == "00000000-0000-4000-8000-000000000001"
        assert exp > int(time.time())

    asyncio.run(_self_check())
    print("sage_auth self-check OK")
