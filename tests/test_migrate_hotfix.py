"""SQLite->Postgres migration hotfixes: uuid5 determinism, checksum,
idempotent re-ingest, and the STORE_TABLE_MAP/migrate-store contract."""
import json
import os
import sqlite3
import sys
import uuid
import asyncio
from pathlib import Path

import asyncpg
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from hermes_ingest import ingest_sessions
from sage_migrate import as_uuid, coerce_uuid, compute_checksum, count_empty_ids, STORE_TABLE_MAP
from hermes_ingest import _build_session_metadata

SCHEMA_DSN = os.environ.get("SAGE_SCHEMA_DSN")


def test_compute_checksum_returns_sha256_hex():
    rows = [{"id": "a", "value": 1}, {"id": "b", "value": 2}]
    result = compute_checksum(rows)
    assert result == compute_checksum(rows)
    assert len(result) == 64
    assert all(c in "0123456789abcdef" for c in result)


def test_as_uuid_deterministic_for_legacy_string():
    u1 = as_uuid("legacy-123", label="session")
    u2 = as_uuid("legacy-123", label="session")
    assert u1 == u2


def test_as_uuid_passthrough_for_valid_uuid():
    uid = "550e8400-e29b-41d4-a716-446655440000"
    assert str(as_uuid(uid, label="session")) == uid


def test_as_uuid_rejects_missing_id():
    with pytest.raises(ValueError):
        as_uuid(None, label="session")
    with pytest.raises(ValueError):
        as_uuid("", label="session")


def test_coerce_uuid_fk_refs_share_parent_namespace():
    assert as_uuid("1", label="node") == coerce_uuid("1", field="from_node_id")
    assert as_uuid("1", label="node") == coerce_uuid("1", field="to_node_id")
    assert as_uuid("1", label="conversation") == coerce_uuid("1", field="conversation_id")
    assert as_uuid("1", label="fact") == coerce_uuid("1", field="fact_id")


def test_store_table_map_covers_migrate_stores():
    assert set(STORE_TABLE_MAP) == {
        "graph_nodes", "graph_edges", "semantic_facts",
        "episodic_conversations", "episodic_messages", "feedback",
    }


def test_count_empty_ids_counts_null_and_empty(tmp_path):
    db = tmp_path / "test.db"
    conn = sqlite3.connect(str(db))
    conn.execute("CREATE TABLE t (id TEXT)")
    conn.execute("INSERT INTO t VALUES ('a')")
    conn.execute("INSERT INTO t VALUES ('')")
    conn.execute("INSERT INTO t VALUES (NULL)")
    conn.commit()
    conn.close()
    assert count_empty_ids(db, "t", "id") == 2


def test_build_session_metadata_allowlist():
    d = {"id": 1, "started_at": "x", "title": "x", "source": "x", "note": "keep"}
    md = _build_session_metadata(d)
    loaded = json.loads(md)
    assert "id" not in loaded
    assert "started_at" not in loaded
    assert "title" not in loaded
    assert "source" not in loaded
    assert loaded == {"note": "keep"}


@pytest.mark.skipif(
    os.environ.get("SAGE_TEST_DSN") is None,
    reason="requires SAGE_TEST_DSN/SAGE_DSN live PostgreSQL",
)
def test_reingest_is_idempotent(tmp_path):
    if SCHEMA_DSN is None:
        pytest.skip("requires SAGE_SCHEMA_DSN")

    async def _run() -> None:
        dsn = os.environ.get("SAGE_TEST_DSN", os.environ.get("SAGE_DSN"))
        db = tmp_path / "state.db"
        with sqlite3.connect(str(db)) as conn:
            conn.execute("CREATE TABLE sessions (id TEXT, started_at REAL, title TEXT, source TEXT)")
            conn.execute("INSERT INTO sessions VALUES ('sess-1', 1700000000.0, 't', 'cli')")
        profile_id = str(uuid.uuid4())
        schema_conn = await asyncpg.connect(SCHEMA_DSN)
        try:
            await schema_conn.fetchval(
                "SELECT create_sage_profile($1, $2, $3, $4)",
                uuid.UUID(profile_id),
                f"reingest-{profile_id[:8]}",
                f"ri{profile_id.replace('-', '')[:14]}",
                f"ingest-test-{profile_id}",
            )
        finally:
            await schema_conn.close()

        pg_conn = await asyncpg.connect(dsn)
        try:
            map1 = await ingest_sessions(str(db), profile_id, pg_conn)
            map2 = await ingest_sessions(str(db), profile_id, pg_conn)
            assert map1 == map2
            assert len(map1) == 1
            from sage_db import set_tenant

            async with pg_conn.transaction():
                await set_tenant(pg_conn, profile_id)
                row = await pg_conn.fetchrow(
                    "SELECT COUNT(*) AS c FROM conversations WHERE profile_id = $1::uuid",
                    uuid.UUID(profile_id),
                )
            assert row["c"] == 1
        finally:
            await pg_conn.close()

    asyncio.run(_run())


def test_build_session_metadata_raises_on_none_guard(tmp_path):
    """_build_session_metadata raises ValueError when guard_text returns None."""
    from hermes_ingest import _build_session_metadata
    from unittest.mock import patch
    import sage_guard

    with patch("hermes_ingest.guard_text", return_value=None):
        with pytest.raises(ValueError, match="PII guard returned None"):
            _build_session_metadata({"extra_field": "some text"})
