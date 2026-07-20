"""sage_llm.chat_json: fence stripping, single retry, LlmError paths."""
from __future__ import annotations

import pytest

import sage_llm
from sage_llm import LlmError, chat_json


@pytest.fixture(autouse=True)
def llm_env(monkeypatch):
    # Literal loopback IP: passes the R-S5 local-endpoint guard without DNS
    # (a bare hostname like "test" would trigger a slow, failing getaddrinfo).
    monkeypatch.setenv("SAGE_LLM_URL", "http://127.0.0.1:9/v1/chat/completions")
    monkeypatch.setenv("SAGE_LLM_MODEL", "test-model")


def _patch_replies(monkeypatch, replies):
    calls = []

    def fake_post(payload, url, timeout):
        calls.append(payload)
        return replies[min(len(calls) - 1, len(replies) - 1)]

    monkeypatch.setattr(sage_llm, "_post", fake_post)
    return calls


def test_plain_json(monkeypatch):
    _patch_replies(monkeypatch, ['{"a": 1}'])
    assert chat_json("s", "u") == {"a": 1}


def test_fenced_json_stripped(monkeypatch):
    _patch_replies(monkeypatch, ['```json\n{"a": 1}\n```'])
    assert chat_json("s", "u") == {"a": 1}


def test_retry_once_then_success(monkeypatch):
    calls = _patch_replies(monkeypatch, ["not json at all", '{"ok": true}'])
    assert chat_json("s", "u") == {"ok": True}
    assert len(calls) == 2
    assert "was not valid JSON" in calls[1]["messages"][1]["content"]


def test_retry_once_then_error(monkeypatch):
    calls = _patch_replies(monkeypatch, ["garbage", "still garbage"])
    with pytest.raises(LlmError):
        chat_json("s", "u")
    assert len(calls) == 2


def test_missing_env_raises(monkeypatch):
    monkeypatch.delenv("SAGE_LLM_URL")
    with pytest.raises(LlmError):
        chat_json("s", "u")


def test_transport_failure_wrapped(monkeypatch):
    def boom(payload, url, timeout):
        raise OSError("connection refused")

    monkeypatch.setattr(sage_llm, "_post", boom)
    with pytest.raises(LlmError):
        chat_json("s", "u")


def test_public_llm_url_blocked(monkeypatch):
    monkeypatch.setenv("SAGE_LLM_URL", "https://api.openai.com/v1/chat/completions")
    with pytest.raises(LlmError, match="not local/private"):
        chat_json("s", "u")


def test_public_llm_url_allowed_with_flag(monkeypatch):
    monkeypatch.setenv("SAGE_LLM_URL", "https://api.openai.com/v1/chat/completions")
    monkeypatch.setenv("SAGE_LLM_ALLOW_REMOTE", "1")

    def fake_post(payload, url, timeout):
        return '{"ok": true}'

    monkeypatch.setattr(sage_llm, "_post", fake_post)
    assert chat_json("s", "u") == {"ok": True}


def test_remote_allow_logs_warning_once(monkeypatch, caplog):
    import logging

    caplog.set_level(logging.WARNING)
    sage_llm._remote_allow_warned = False
    monkeypatch.setenv("SAGE_LLM_URL", "https://api.openai.com/v1/chat/completions")
    monkeypatch.setenv("SAGE_LLM_ALLOW_REMOTE", "1")
    monkeypatch.setattr(sage_llm, "_post", lambda *a, **k: '{"ok": true}')
    chat_json("s", "u")
    chat_json("s", "u")
    warnings = [r for r in caplog.records if "SAGE_LLM_ALLOW_REMOTE" in r.message]
    assert len(warnings) == 1
