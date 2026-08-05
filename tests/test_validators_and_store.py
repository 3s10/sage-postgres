"""Unit tests for shared validators and store upsert SQL constants."""
from __future__ import annotations

import pytest

from sage_store import EMBEDDING_UPSERT_SQL, FACT_UPSERT_SQL
from sage_validators import bound_metadata, finite_embedding


def test_bound_metadata_ok():
    assert bound_metadata({"a": 1}) == {"a": 1}


def test_bound_metadata_rejects_huge():
    with pytest.raises(ValueError, match="metadata must be"):
        bound_metadata({"blob": "x" * 70_000})


def test_finite_embedding_rejects_nan():
    with pytest.raises(ValueError, match="NaN or Inf"):
        finite_embedding([0.0, float("nan")])


def test_finite_embedding_allows_none():
    assert finite_embedding(None) is None


def test_upsert_sql_present():
    assert "ON CONFLICT (profile_id, text_hash)" in FACT_UPSERT_SQL
    assert "fact_embeddings_384" in EMBEDDING_UPSERT_SQL
