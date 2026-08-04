"""S0 runner unit tests (no live DB)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from run_skills_s0 import _variants  # noqa: E402


def test_variants_preserves_multiset():
    ins = ["a", "b", "c"]
    v = _variants(ins)
    assert sorted(v["proposal"]) == sorted(ins)
    assert sorted(v["c1_shuffled"]) == sorted(ins)
    assert v["c2_recency"] == list(reversed(ins))
