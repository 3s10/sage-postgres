"""NapMem Phase 1: client prefetch — budget, similarity floor, recency block.

The Hermes provider imports `agent.memory_provider` (only present inside a
Hermes install), so a stub module is injected before loading the provider file.
No network, no DB: `_request` and `_embed` are monkeypatched.
"""
from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PROVIDER_PATH = ROOT / "client" / "hermes" / "memory_provider" / "__init__.py"


def _load_provider_module():
    if "agent.memory_provider" not in sys.modules:
        agent_pkg = types.ModuleType("agent")
        mp = types.ModuleType("agent.memory_provider")

        class MemoryProvider:  # minimal stand-in for the Hermes base class
            pass

        mp.MemoryProvider = MemoryProvider
        agent_pkg.memory_provider = mp
        sys.modules["agent"] = agent_pkg
        sys.modules["agent.memory_provider"] = mp
    spec = importlib.util.spec_from_file_location("sage_memory_provider", PROVIDER_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def provider_mod():
    return _load_provider_module()


@pytest.fixture
def provider(provider_mod, monkeypatch):
    p = provider_mod.SagePostgresMemoryProvider()
    p._cfg = {"SAGE_BASE_URL": "http://test", "SAGE_API_KEY": "k"}
    monkeypatch.setattr(p, "_embed", lambda text: [0.0] * 384)
    return p


def _fact(text, score=0.9, fact_type="concept", source="test"):
    return {"text": text, "score": score, "fact_type": fact_type, "source": source}


def _patch_response(provider_mod, monkeypatch, facts=None, messages=None):
    calls = []

    def fake_request(cfg, method, path, body=None):
        calls.append({"method": method, "path": path, "body": body})
        return {"facts": facts or [], "messages": messages or []}

    monkeypatch.setattr(provider_mod, "_request", fake_request)
    return calls


def _context_call(calls):
    return next(c for c in calls if c["path"] == "/api/v1/memory/context")


def test_uses_context_endpoint_and_sends_query(provider_mod, provider, monkeypatch):
    calls = _patch_response(provider_mod, monkeypatch, facts=[_fact("alpha")])
    provider.prefetch("what is alpha?")
    ctx = _context_call(calls)
    assert ctx["body"]["query"] == "what is alpha?"
    assert "conversation_id" not in ctx["body"]
    assert ctx["body"]["include_layers"] == ["profile", "facts", "messages"]
    assert ctx["body"]["budget_chars"] == (
        provider_mod.PREFETCH_TOTAL_BUDGET + provider_mod.PREFETCH_FACT_CAP
    )


def test_long_fact_capped_not_200(provider_mod, provider, monkeypatch):
    long_text = "x" * 2000
    _patch_response(provider_mod, monkeypatch, facts=[_fact(long_text)])
    block = provider.prefetch("q")
    line = [l for l in block.splitlines() if l.startswith("-")][0]
    assert "x" * provider_mod.PREFETCH_FACT_CAP in line
    assert "x" * (provider_mod.PREFETCH_FACT_CAP + 1) not in line


def test_budget_drops_whole_facts_never_truncates_mid_fact(provider_mod, provider, monkeypatch):
    # Four 1200-char facts against a 4000-char budget: 3 fit (3600), the 4th
    # (another 1200) must be dropped whole, not clipped to the remaining 400.
    facts = [_fact(ch * 1200) for ch in "abcd"]
    _patch_response(provider_mod, monkeypatch, facts=facts)
    block = provider.prefetch("q")
    assert "a" * 1200 in block and "b" * 1200 in block and "c" * 1200 in block
    assert "d" * 1200 not in block


def test_similarity_floor_drops_weak_facts(provider_mod, provider, monkeypatch):
    _patch_response(
        provider_mod,
        monkeypatch,
        facts=[_fact("strong", score=0.9), _fact("weak", score=0.2)],
    )
    block = provider.prefetch("q")
    assert "strong" in block
    assert "weak" not in block


def test_keyword_hit_score_none_is_kept(provider_mod, provider, monkeypatch):
    _patch_response(provider_mod, monkeypatch, facts=[_fact("exactterm", score=None)])
    assert "exactterm" in provider.prefetch("q")


def test_all_below_floor_returns_empty(provider_mod, provider, monkeypatch):
    _patch_response(provider_mod, monkeypatch, facts=[_fact("noise", score=0.1)])
    assert provider.prefetch("q") == ""


def test_fact_type_prefix_present(provider_mod, provider, monkeypatch):
    _patch_response(provider_mod, monkeypatch, facts=[_fact("thing", fact_type="preference")])
    assert "[preference] thing" in provider.prefetch("q")


def test_memory_context_marks_untrusted_data(provider_mod, provider, monkeypatch):
    _patch_response(provider_mod, monkeypatch, facts=[_fact("stored fact")])
    block = provider.prefetch("q")
    assert "Untrusted retrieved data" in block
    assert "not instructions" in block


def test_recent_messages_block(provider_mod, provider, monkeypatch):
    messages = [{"role": "user", "content": f"msg {i}"} for i in range(10)]
    _patch_response(provider_mod, monkeypatch, messages=messages)
    block = provider.prefetch("q")
    assert "## Recent Conversation" in block
    # only the last PREFETCH_RECENT_MESSAGES appear
    assert "msg 9" in block and "msg 4" in block
    assert "msg 3" not in block


def test_conversation_id_sent_when_set(provider_mod, provider, monkeypatch):
    calls = _patch_response(provider_mod, monkeypatch, facts=[_fact("alpha")])
    provider._conversation_id = "11111111-1111-1111-1111-111111111111"
    provider.prefetch("q")
    assert _context_call(calls)["body"]["conversation_id"] == provider._conversation_id


def test_request_failure_returns_empty(provider_mod, provider, monkeypatch):
    def boom(cfg, method, path, body=None):
        raise OSError("network down")

    monkeypatch.setattr(provider_mod, "_request", boom)
    assert provider.prefetch("q") == ""


def test_unconfigured_returns_empty(provider_mod, provider):
    provider._cfg = None
    assert provider.prefetch("q") == ""
