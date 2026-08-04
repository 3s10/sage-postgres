"""Unit tests for sage_admin IoC-only credential policy (no live DB)."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from sage_admin import _audit_event, _require_ioc_confirm  # noqa: E402


def test_require_ioc_confirm_refuses_without_flag():
    args = argparse.Namespace(confirm_ioc=False)
    with pytest.raises(SystemExit) as exc:
        _require_ioc_confirm(args)
    assert exc.value.code == 2


def test_require_ioc_confirm_passes_with_flag():
    _require_ioc_confirm(argparse.Namespace(confirm_ioc=True))


def test_audit_event_marks_ioc_trigger():
    ev = _audit_event("key in CI log", revoke_only=False)
    assert ev["trigger"] == "ioc"
    assert ev["action"] == "reissue"
    assert "key in CI log" in ev["reason"]

    ev2 = _audit_event("stolen laptop", revoke_only=True)
    assert ev2["action"] == "revoke_only"
