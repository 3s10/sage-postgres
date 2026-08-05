"""NapMem Phase 2a: sync_turn episodic dual-write (mocked, no network)."""
from __future__ import annotations

import pytest
from test_prefetch_budget import _load_provider_module


@pytest.fixture(scope="module")
def provider_mod():
    return _load_provider_module()


@pytest.fixture
def provider(provider_mod, monkeypatch):
    p = provider_mod.SagePostgresMemoryProvider()
    p._cfg = {"SAGE_BASE_URL": "http://test", "SAGE_API_KEY": "k"}
    monkeypatch.setattr(p, "_embed", lambda text: [0.0] * 384)
    return p


def _capture(provider_mod, monkeypatch, conv_id="11111111-1111-1111-1111-111111111111"):
    calls = []

    def fake_request(cfg, method, path, body=None):
        calls.append({"method": method, "path": path, "body": body})
        if path == "/api/v1/conversations/ensure":
            return {"conversation_id": conv_id}
        if path == "/api/v1/conversations":
            return {"conversation_id": conv_id}
        return {}

    monkeypatch.setattr(provider_mod, "_request", fake_request)
    return calls


def test_episodic_only_by_default(provider_mod, provider, monkeypatch):
    calls = _capture(provider_mod, monkeypatch)
    provider.sync_turn("hello", "world", session_id="s1")
    paths = [c["path"] for c in calls]
    assert paths[0] == "/api/v1/conversations/ensure"
    assert paths[1].endswith("/messages/batch")
    assert calls[1]["body"] == {
        "messages": [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "world"},
        ],
    }
    # Phase 2c default: no legacy turn-blob store
    assert "/api/v1/memory/store" not in paths


def test_conversation_created_once(provider_mod, provider, monkeypatch):
    calls = _capture(provider_mod, monkeypatch)
    provider.sync_turn("a", "b")
    provider.sync_turn("c", "d")
    assert [c["path"] for c in calls].count("/api/v1/conversations/ensure") == 1


def test_legacy_off_stops_blob_writes(provider_mod, provider, monkeypatch):
    provider._cfg["SAGE_LEGACY_TURN_FACTS"] = "off"
    calls = _capture(provider_mod, monkeypatch)
    provider.sync_turn("a", "b")
    assert all(c["path"] != "/api/v1/memory/store" for c in calls)
    assert any(c["path"].endswith("/messages/batch") for c in calls)


def test_legacy_on_logs_warning_once(provider_mod, provider, monkeypatch, caplog):
    import logging

    provider._cfg["SAGE_LEGACY_TURN_FACTS"] = "on"
    caplog.set_level(logging.WARNING)
    calls = _capture(provider_mod, monkeypatch)
    provider.sync_turn("a", "b")
    provider.sync_turn("c", "d")
    warnings = [r for r in caplog.records if "SAGE_LEGACY_TURN_FACTS=on" in r.message]
    assert len(warnings) == 1
    assert calls[-1]["path"] == "/api/v1/memory/store"


def test_episodic_failure_logs_warning_once(provider_mod, provider, monkeypatch, caplog):
    import logging

    caplog.set_level(logging.WARNING)

    def fake_request(cfg, method, path, body=None):
        if path == "/api/v1/conversations/ensure":
            raise OSError("boom")
        return {}

    monkeypatch.setattr(provider_mod, "_request", fake_request)
    provider.sync_turn("a", "b")
    provider.sync_turn("c", "d")
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING and "episodic sync" in r.message]
    assert len(warnings) == 1


def test_conversation_failure_skips_legacy_by_default(provider_mod, provider, monkeypatch):
    calls = []

    def fake_request(cfg, method, path, body=None):
        if path == "/api/v1/conversations/ensure":
            raise OSError("boom")
        calls.append({"path": path, "body": body})
        return {}

    monkeypatch.setattr(provider_mod, "_request", fake_request)
    provider.sync_turn("a", "b")
    assert calls == []
    assert provider._conversation_id is None


def test_conversation_failure_still_writes_legacy_when_enabled(provider_mod, provider, monkeypatch):
    provider._cfg["SAGE_LEGACY_TURN_FACTS"] = "on"
    calls = []

    def fake_request(cfg, method, path, body=None):
        if path == "/api/v1/conversations/ensure":
            raise OSError("boom")
        calls.append({"path": path, "body": body})
        return {}

    monkeypatch.setattr(provider_mod, "_request", fake_request)
    provider.sync_turn("a", "b")
    assert [c["path"] for c in calls] == ["/api/v1/memory/store"]
    assert provider._conversation_id is None


def test_prefetch_uses_conversation_after_sync(provider_mod, provider, monkeypatch):
    calls = _capture(provider_mod, monkeypatch, conv_id="22222222-2222-2222-2222-222222222222")
    provider.sync_turn("a", "b")

    ctx_calls = []

    def fake_ctx(cfg, method, path, body=None):
        if path == "/api/v1/memory/context":
            ctx_calls.append(body)
        return {"facts": [], "messages": []}

    monkeypatch.setattr(provider_mod, "_request", fake_ctx)
    provider.prefetch("q")
    assert ctx_calls[0]["conversation_id"] == "22222222-2222-2222-2222-222222222222"


def test_ensure_sends_hermes_session_id(provider_mod, provider, monkeypatch):
    calls = _capture(provider_mod, monkeypatch)
    provider.sync_turn("a", "b", session_id="sess-xyz")
    assert calls[0]["path"] == "/api/v1/conversations/ensure"
    assert calls[0]["body"]["hermes_session_id"] == "sess-xyz"


def test_initialize_resets_conversation_on_new_session(provider_mod, provider, monkeypatch):
    calls = _capture(provider_mod, monkeypatch, conv_id="aaaa")
    monkeypatch.setattr(
        provider_mod,
        "_load_env",
        lambda: {"SAGE_BASE_URL": "http://test", "SAGE_API_KEY": "k"},
    )
    provider.initialize("session-one")
    provider.sync_turn("a", "b", session_id="session-one")
    assert len([c for c in calls if c["path"].endswith("/ensure")]) == 1
    provider.initialize("session-two")
    provider.sync_turn("c", "d", session_id="session-two")
    assert len([c for c in calls if c["path"].endswith("/ensure")]) == 2
