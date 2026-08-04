"""Tests that reload modules and must run in isolation."""
import importlib

import pytest

import sage_config
import sage_guard
import sage_mcp_server

# Run this file last to avoid polluting sibling tests.
pytestmark = pytest.mark.order("last")


@pytest.fixture(params=["INVALID", "reject_typo", ""])
def bad(request):
    return request.param


def _reload_config_stack() -> None:
    """Config guards live in sage_config; server re-imports it on reload."""
    importlib.reload(sage_config)
    importlib.reload(sage_mcp_server)


def test_missing_dsn_exits(monkeypatch):
    monkeypatch.setenv("SAGE_DSN", "")
    with pytest.raises(SystemExit):
        _reload_config_stack()


def test_invalid_env_int_exits(monkeypatch):
    monkeypatch.setenv("SAGE_PORT", "notanint")
    with pytest.raises(SystemExit):
        _reload_config_stack()


def test_multi_worker_exits(monkeypatch):
    monkeypatch.setenv("SAGE_WORKERS", "2")
    monkeypatch.setenv("SAGE_RATE_LIMIT_BACKEND", "memory")
    with pytest.raises(SystemExit):
        _reload_config_stack()


def test_invalid_pii_policy_fails_startup(monkeypatch, bad):
    monkeypatch.setenv("SAGE_PII_POLICY", bad)
    with pytest.raises(SystemExit):
        importlib.reload(sage_guard)
