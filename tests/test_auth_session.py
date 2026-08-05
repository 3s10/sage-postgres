"""Session token + verify-cache unit tests (no DB)."""
from __future__ import annotations

import time

import pytest

from sage_auth import (
    AuthenticationError,
    clear_verify_cache,
    mint_session_token,
    verify_session_token,
    _cache_put,
    _cache_get,
)


@pytest.fixture(autouse=True)
def _clear_cache():
    clear_verify_cache()
    yield
    clear_verify_cache()


def test_mint_and_verify_session_roundtrip():
    pid = "00000000-0000-4000-8000-000000000001"
    token, exp = mint_session_token(pid, ttl_s=120)
    assert token.startswith("sage1.")
    assert exp > int(time.time())
    assert verify_session_token(token) == pid


def test_tampered_session_rejected():
    token, _ = mint_session_token("00000000-0000-4000-8000-000000000001", ttl_s=60)
    bad = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
    with pytest.raises(AuthenticationError):
        verify_session_token(bad)


def test_expired_session_rejected(monkeypatch):
    token, _ = mint_session_token("00000000-0000-4000-8000-000000000001", ttl_s=60)
    future = time.time() + 10_000
    monkeypatch.setattr("sage_auth.time.time", lambda: future)
    with pytest.raises(AuthenticationError):
        verify_session_token(token)


def test_verify_cache_roundtrip():
    assert _cache_get("api-key-xyz") is None
    _cache_put("api-key-xyz", "profile-1")
    assert _cache_get("api-key-xyz") == "profile-1"
