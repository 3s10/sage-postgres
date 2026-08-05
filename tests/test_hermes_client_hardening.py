"""R8-H1: Hermes memory provider client hardening."""
from __future__ import annotations

import importlib.util
import os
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

        class MemoryProvider:
            pass

        mp.MemoryProvider = MemoryProvider
        agent_pkg.memory_provider = mp
        sys.modules["agent"] = agent_pkg
        sys.modules["agent.memory_provider"] = mp
    spec = importlib.util.spec_from_file_location("sage_memory_provider", PROVIDER_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_env_file_world_readable_raises(tmp_path, monkeypatch):
    if os.name == "nt":
        pytest.skip("Unix permission check only")
    mod = _load_provider_module()
    env = tmp_path / "sage.env"
    env.write_text("SAGE_BASE_URL=http://127.0.0.1:8744\nSAGE_API_KEY=secret\n")
    env.chmod(0o644)
    monkeypatch.setattr(mod, "ENV_FILE", env)
    with pytest.raises(RuntimeError, match="group/world readable"):
        mod._check_env_file_permissions()


def test_env_file_mode_600_ok(tmp_path, monkeypatch):
    if os.name == "nt":
        pytest.skip("Unix permission check only")
    mod = _load_provider_module()
    env = tmp_path / "sage.env"
    env.write_text("SAGE_BASE_URL=http://127.0.0.1:8744\n")
    env.chmod(0o600)
    monkeypatch.setattr(mod, "ENV_FILE", env)
    mod._check_env_file_permissions()


def test_profile_doc_prefetch_includes_untrusted_banner(monkeypatch):
    mod = _load_provider_module()
    p = mod.SagePostgresMemoryProvider()
    p._cfg = {"SAGE_BASE_URL": "http://test", "SAGE_API_KEY": "k"}
    monkeypatch.setattr(p, "_embed", lambda text: [0.1] * 384)
    monkeypatch.setattr(
        mod,
        "_request",
        lambda cfg, method, path, body=None: {
            "profile": {"text": "User likes terse answers.", "updated_at": None, "truncated": False},
            "facts": [],
            "messages": [],
        },
    )
    out = p.prefetch("hello")
    assert "Untrusted retrieved data" in out
    assert "User likes terse answers." in out
