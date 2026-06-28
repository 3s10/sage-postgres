"""Tests for sage_guard."""
import importlib

import pytest

import sage_guard


def test_guard_text_rejects_pii():
    with pytest.raises(sage_guard.PiiRejectionError):
        sage_guard.guard_text("my ssn is 078-05-1120", policy=sage_guard.PiiPolicy.REJECT)


def test_guard_text_passthrough_off():
    assert sage_guard.guard_text("my ssn is 078-05-1120", policy=sage_guard.PiiPolicy.OFF) ==            "my ssn is 078-05-1120"
