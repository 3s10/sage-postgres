"""S0 runner unit tests (no live DB)."""
from __future__ import annotations

import sys
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from export_skills import fetch_profile_ids  # noqa: E402
from run_skills_s0 import _variants  # noqa: E402


def test_variants_preserves_multiset():
    ins = ["a", "b", "c"]
    v = _variants(ins)
    assert sorted(v["proposal"]) == sorted(ins)
    assert sorted(v["c1_shuffled"]) == sorted(ins)
    assert v["c2_recency"] == list(reversed(ins))


@pytest.mark.asyncio
async def test_fetch_profile_ids_uses_list_profile_ids():
    pid = uuid.uuid4()
    conn = AsyncMock()
    conn.fetch = AsyncMock(return_value=[{"list_profile_ids": pid}])
    conn.close = AsyncMock()
    with patch("export_skills.asyncpg.connect", AsyncMock(return_value=conn)):
        assert await fetch_profile_ids("postgresql://sage_app@localhost/sage") == [str(pid)]
    conn.fetch.assert_awaited_once_with("SELECT list_profile_ids()")
