"""NapMem Phase 3 (profile doc prepend, TTL) + Phase 4 (gated tools)."""
from __future__ import annotations

import json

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


def _routes(provider_mod, monkeypatch, routes):
    calls = []

    def fake_request(cfg, method, path, body=None):
        calls.append({"method": method, "path": path, "body": body})
        for prefix, resp in routes.items():
            if path.startswith(prefix):
                return resp
        return {}

    monkeypatch.setattr(provider_mod, "_request", fake_request)
    return calls


# ── Phase 3: profile doc ────────────────────────────────────────────────────

def test_profile_doc_prepended(provider_mod, provider, monkeypatch):
    _routes(provider_mod, monkeypatch, {
        "/api/v1/memory/context": {
            "profile": {"text": "Operator runs a GRC pipeline.", "truncated": False},
            "facts": [],
            "messages": [],
        },
    })
    block = provider.prefetch("q")
    assert block.startswith("## User Profile\n\n")
    assert provider_mod._UNTRUSTED_PROFILE_BANNER in block
    assert "Operator runs a GRC pipeline." in block


def test_profile_doc_ttl_cached(provider_mod, provider, monkeypatch):
    calls = _routes(provider_mod, monkeypatch, {
        "/api/v1/memory/context": {
            "profile": {"text": "doc", "truncated": False},
            "facts": [],
            "messages": [],
        },
    })
    provider.prefetch("q1")
    provider.prefetch("q2")
    ctx_calls = [c for c in calls if c["path"] == "/api/v1/memory/context"]
    assert len(ctx_calls) == 2
    assert ctx_calls[0]["body"]["include_layers"] == ["profile", "facts", "messages"]
    # Second turn uses TTL cache — no profile layer round-trip bytes.
    assert ctx_calls[1]["body"]["include_layers"] == ["facts", "messages"]


def test_profile_doc_failure_degrades_silently(provider_mod, provider, monkeypatch, caplog):
    def fake_request(cfg, method, path, body=None):
        raise OSError("down")

    monkeypatch.setattr(provider_mod, "_request", fake_request)
    with caplog.at_level("WARNING"):
        assert provider.prefetch("q") == ""
    assert any("prefetch failed" in r.message for r in caplog.records)


# ── Phase 4: gated tools ────────────────────────────────────────────────────

def test_tools_dark_by_default(provider_mod, provider):
    assert provider.get_tool_schemas() == []
    out = json.loads(provider.handle_tool_call("sage_search_memory", {"query": "x"}))
    assert "error" in out


def test_tools_exposed_at_full_tier(provider_mod, provider):
    provider._cfg["SAGE_TOOL_TIER"] = "full"
    schemas = provider.get_tool_schemas()
    assert [s["name"] for s in schemas] == [
        "sage_search_memory", "sage_get_messages", "sage_list_topics", "sage_read_topic",
    ]
    assert "at most 2 memory tool calls" in provider.system_prompt_block()


def test_search_tool_happy_path(provider_mod, provider, monkeypatch):
    provider._cfg["SAGE_TOOL_TIER"] = "full"
    _routes(provider_mod, monkeypatch, {
        "/api/v1/memory/search": {"results": [
            {"id": "f1", "fact_type": "fact", "text": "hello", "score": 0.9, "source": "x"}
        ]},
    })
    out = json.loads(provider.handle_tool_call("sage_search_memory", {"query": "hello"}))
    assert out["results"][0] == {"fact_id": "f1", "fact_type": "fact", "text": "hello", "score": 0.9}


def test_search_tool_missing_query(provider_mod, provider):
    provider._cfg["SAGE_TOOL_TIER"] = "full"
    out = json.loads(provider.handle_tool_call("sage_search_memory", {}))
    assert "missing required argument" in out["error"]


def test_read_topic_tool(provider_mod, provider, monkeypatch):
    provider._cfg["SAGE_TOOL_TIER"] = "full"
    _routes(provider_mod, monkeypatch, {
        "/api/v1/topics/t1": {"title": "GRC", "narrative": "story", "record_ids": ["r1"], "summary": "s"},
    })
    out = json.loads(provider.handle_tool_call("sage_read_topic", {"topic_id": "t1"}))
    assert out == {"title": "GRC", "narrative": "story", "record_ids": ["r1"]}


def test_tool_http_failure_returns_error_json(provider_mod, provider, monkeypatch):
    provider._cfg["SAGE_TOOL_TIER"] = "full"

    def boom(cfg, method, path, body=None):
        raise OSError("network down")

    monkeypatch.setattr(provider_mod, "_request", boom)
    out = json.loads(provider.handle_tool_call("sage_list_topics", {}))
    assert out["error"] == "memory tool failed"
    assert "network" not in out["error"]


def test_unknown_tool(provider_mod, provider):
    provider._cfg["SAGE_TOOL_TIER"] = "full"
    out = json.loads(provider.handle_tool_call("sage_delete_everything", {}))
    assert "unknown tool" in out["error"]


def test_tool_call_hard_cap(provider_mod, provider, monkeypatch):
    provider._cfg["SAGE_TOOL_TIER"] = "full"
    _routes(provider_mod, monkeypatch, {"/api/v1/topics": {"topics": []}})
    provider.handle_tool_call("sage_list_topics", {})
    provider.handle_tool_call("sage_list_topics", {})
    out = json.loads(provider.handle_tool_call("sage_list_topics", {}))
    assert out["error"] == "memory tool budget exhausted (max 2 per turn)"


# ── Phase 3 worker: pure helper ─────────────────────────────────────────────

def test_truncate_sentence():
    import os
    os.environ.setdefault("SAGE_DSN", "postgresql://sage_app@localhost/sage")
    from sage_consolidate import _truncate_sentence

    assert _truncate_sentence("short", 100) == "short"
    long = ("A sentence. " * 50).strip()
    out = _truncate_sentence(long, 100)
    assert len(out) <= 100 and out.endswith(".")
