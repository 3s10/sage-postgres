"""Tests that reload modules and must run in isolation."""
import importlib

import pytest

import sage_guard
import sage_mcp_server

# Run this file last to avoid polluting sibling tests.
pytestmark = pytest.mark.order("last")


@pytest.fixture(params=["INVALID", "reject_typo", ""])
def bad(request):
    return request.param


def test_missing_dsn_exits(monkeypatch):
    monkeypatch.setenv("SAGE_DSN", "")
    with pytest.raises(SystemExit):
        importlib.reload(sage_mcp_server)


def test_invalid_env_int_exits(monkeypatch):
    monkeypatch.setenv("SAGE_PORT", "notanint")
    with pytest.raises(SystemExit):
        importlib.reload(sage_mcp_server)


def test_multi_worker_without_backend_exits(monkeypatch):
    monkeypatch.setenv("SAGE_WORKERS", "2")
    monkeypatch.delenv("SAGE_RATE_LIMIT_BACKEND", raising=False)
    with pytest.raises(SystemExit):
        importlib.reload(sage_mcp_server)


def test_invalid_pii_policy_fails_startup(monkeypatch, bad):
    monkeypatch.setenv("SAGE_PII_POLICY", bad)
    with pytest.raises(SystemExit):
        importlib.reload(sage_guard)
