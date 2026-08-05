"""Sanity checks for schema/17_active_retrieval.sql (no live DB)."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SQL = (ROOT / "schema" / "17_active_retrieval.sql").read_text()


def test_partial_hnsw_and_active_column_defined():
    assert "ADD COLUMN IF NOT EXISTS active BOOLEAN" in SQL
    assert "idx_fact_embeddings_384_hnsw_active" in SQL
    assert "WHERE active" in SQL
    assert "sage_sync_embedding_active" in SQL


def test_deploy_lists_include_17():
    deploy = (ROOT / "schema" / "deploy_schema.sh").read_text()
    host = (ROOT / "scripts" / "deploy_sage_host.sh").read_text()
    assert "17_active_retrieval.sql" in deploy
    assert "17_active_retrieval.sql" in host
