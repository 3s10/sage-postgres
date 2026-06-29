"""Hermes ingest transaction semantics."""
from __future__ import annotations

import inspect

import hermes_ingest


def test_main_wraps_ingest_in_single_transaction():
    src = inspect.getsource(hermes_ingest.main)
    assert "async with pg_conn.transaction():" in src
    assert "_acquire_profile_lock" in src
