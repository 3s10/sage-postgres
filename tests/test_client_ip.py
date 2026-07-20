"""R3-S5: trusted proxy list for X-Forwarded-For."""
from __future__ import annotations

from types import SimpleNamespace

from sage_mcp_server import _client_ip


def _req(host: str, headers: dict | None = None):
    return SimpleNamespace(
        client=SimpleNamespace(host=host),
        headers=headers or {},
    )


def test_direct_client_ip_when_not_trusted_proxy():
    assert _client_ip(_req("203.0.113.5")) == "203.0.113.5"


def test_xff_ignored_when_peer_not_trusted_proxy():
    req = _req("203.0.113.5", {"x-forwarded-for": "198.51.100.9"})
    assert _client_ip(req) == "203.0.113.5"


def test_xff_honored_from_loopback_proxy():
    req = _req("127.0.0.1", {"x-forwarded-for": "198.51.100.9, 10.0.0.1"})
    assert _client_ip(req) == "198.51.100.9"
