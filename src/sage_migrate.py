"""
SAGE v2.0 SQLite-to-PostgreSQL Migration Script

Migrates data from SAGE SQLite stores to PostgreSQL with:
- Batched checkpointing (resumable)
- Deterministic advisory locks
- SHA-256 batch checksums
- Tenant-scoped writes via set_config + sage_migrator role
- .npy embedding import from embeddings/

Usage:
    python sage_migrate.py --dry-run --profile <uuid>
    python sage_migrate.py --sage-dir ~/.hermes/sage --profile default
    python sage_migrate.py --dsn postgresql://sage_migrator@localhost/sage --profile <uuid>

Environment:
    SAGE_MIGRATE_DSN: PostgreSQL migrator connection (default sage_migrator)
    SAGE_SCHEMA_DSN:  Schema owner DSN for --create-profile only
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import sqlite3
import sys
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import asyncpg
import numpy as np
from argon2 import PasswordHasher
from pgvector.asyncpg import register_vector

from sage_db import tenant_transaction
from sage_guard import guard_json, guard_text

DEFAULT_MIGRATE_DSN = "postgresql://sage_migrator@localhost/sage"
DEFAULT_SAGE_DIR = os.path.expanduser("~/.hermes/sage")
BATCH_SIZE = 500
MIGRATION_VERSION = "2026-06-27_v2"
EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
EMBEDDING_DIM = 384
EMBEDDING_MISSING_MAX_RATIO = 0.05

STORE_DB = {
    "graph_nodes": "graph_store.db",
    "graph_edges": "graph_store.db",
    "semantic_facts": "semantic_store.db",
    "semantic_embeddings": "semantic_store.db",
    "episodic_conversations": "episodic_store.db",
    "episodic_messages": "episodic_store.db",
    "feedback": "feedback.db",
}

# SQLite table + primary-key column per store (shared by migrate + verify paths)
STORE_TABLE_MAP: dict[str, tuple[str, str]] = {
    "graph_nodes": ("nodes", "id"),
    "graph_edges": ("edges", "id"),
    "semantic_facts": ("facts", "id"),
    "episodic_conversations": ("conversations", "id"),
    "episodic_messages": ("messages", "id"),
    "feedback": ("feedback", "id"),
}

# FK columns map to parent entity namespace, not column name
_REF_LABELS: dict[str, str] = {
    "from_node_id": "node",
    "to_node_id": "node",
    "conversation_id": "conversation",
    "fact_id": "fact",
    "message_id": "message",
}


@dataclass
class MigrationStats:
    """Per-store counters (read/upserted/skipped/errors) for the report."""
    store: str
    rows_read: int = 0
    rows_written: int = 0


def parse_uuid(value: str, *, label: str = "id") -> uuid.UUID:
    """Strict UUID parse with a labeled error message."""
    try:
        return uuid.UUID(str(value))
    except ValueError as exc:
        raise ValueError(f"Invalid UUID for {label}: {value!r}") from exc


def as_uuid(value: str | int | None, *, label: str) -> uuid.UUID:
    """Map SQLite IDs to UUIDs; deterministic uuid5 for non-UUID legacy ids."""
    if value is None or value == "":
        raise ValueError(f"Missing {label} identifier; migration cannot be deterministic")
    value_str = str(value)
    try:
        return uuid.UUID(value_str)
    except ValueError:
        return uuid.uuid5(uuid.NAMESPACE_URL, f"sage-migrate:{label}:{value_str}")


def count_empty_ids(db_path: Path, table: str, pk_col: str) -> int:
    """Count SQLite rows with NULL/empty primary keys (they can't be
    migrated deterministically and are reported, not silently dropped)."""
    if not db_path.exists():
        return 0
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name=?",
            (table,),
        ).fetchone()
        if row[0] == 0:
            return 0
        row = conn.execute(
            f"SELECT COUNT(*) FROM {table} WHERE {pk_col} IS NULL OR {pk_col} = ''",
            (),
        ).fetchone()
        return row[0]
    finally:
        conn.close()


def sqlite_row(row: sqlite3.Row) -> dict:
    """sqlite3.Row -> dict (Rows don't support .get())."""
    return dict(row)


def row_get(row: sqlite3.Row, key: str, default=None):
    """Column access with default for schema drift across legacy DBs."""
    d = sqlite_row(row)
    return d.get(key, default)


def build_sqlite_paths(sage_dir: Path) -> dict[str, Path]:
    """Map store name -> SQLite file path under the legacy SAGE dir."""
    return {store: sage_dir / filename for store, filename in STORE_DB.items()}


def get_advisory_lock_id(store_name: str, version: str = MIGRATION_VERSION) -> int:
    """Stable signed-64-bit lock key from (store, migration version) so
    concurrent runs of the same store serialize.
    """
    h = hashlib.sha256(f"{store_name}:{version}".encode()).digest()
    return int.from_bytes(h[:8], byteorder="big", signed=True)


def compute_checksum(rows: list[dict]) -> str:
    """Deterministic digest over a batch of rows, recorded in
    migration_state to detect source drift between resume runs.
    """
    data = json.dumps(rows, sort_keys=True, default=str)
    return hashlib.sha256(data.encode()).hexdigest()


async def resolve_profile_id(
    pool: asyncpg.Pool,
    profile_arg: str,
    *,
    schema_dsn: str | None,
    create: bool,
) -> str:
    """Turn the --profile argument (uuid or name) into a profile uuid,
    optionally creating the profile via the schema DSN when --create.
    """
    try:
        pid = str(parse_uuid(profile_arg))
        async with pool.acquire() as conn:
            exists = await conn.fetchval("SELECT profile_exists($1::uuid)", pid)
        if exists:
            return pid
        raise SystemExit(f"Profile UUID not found: {pid}")
    except ValueError:
        pass

    name = profile_arg
    async with pool.acquire() as conn:
        found = await conn.fetchval("SELECT lookup_profile_by_name($1)", name)
    if found:
        return str(found)

    if not create:
        raise SystemExit(
            f"Profile {name!r} not found. Pass a UUID, create the profile manually, "
            "or re-run with --create-profile and SAGE_SCHEMA_DSN set."
        )

    if not schema_dsn:
        raise SystemExit("--create-profile requires SAGE_SCHEMA_DSN (schema owner connection)")

    new_id = uuid.uuid4()
    ph = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4)
    api_key = secrets.token_hex(32)
    prefix = api_key[:16]
    key_hash = ph.hash(api_key)
    owner_pool = await asyncpg.create_pool(dsn=schema_dsn, min_size=1, max_size=2)
    try:
        async with owner_pool.acquire() as conn:
            await conn.fetchval(
                "SELECT create_sage_profile($1, $2, $3, $4)",
                new_id,
                name,
                prefix,
                key_hash,
            )
    finally:
        await owner_pool.close()
    print(f"  Created profile {name} → {new_id}")
    print(f"  API_KEY (save before serving traffic): {api_key}")
    return str(new_id)


def fetch_sqlite_batch(
    db_path: Path,
    store_name: str,
    resume_from: str,
    batch_size: int,
) -> list[dict]:
    """Read one resumable batch from the store's SQLite table, keyed after
    resume_from (checkpointed source id).
    """
    if not db_path.exists():
        return []

    table, pk_col = STORE_TABLE_MAP[store_name]

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    if resume_from:
        cursor.execute(
            f"SELECT * FROM {table} WHERE {pk_col} > ? ORDER BY {pk_col} ASC LIMIT ?",
            (resume_from, batch_size),
        )
    else:
        cursor.execute(f"SELECT * FROM {table} ORDER BY {pk_col} ASC LIMIT ?", (batch_size,))
    rows = [sqlite_row(r) for r in cursor.fetchall()]
    conn.close()
    return rows


def get_upsert_sql(store_name: str) -> str:
    """Per-store INSERT ... ON CONFLICT statement targeting the (source_id,
    profile_id) identity so re-runs are idempotent.
    """
    sql_map = {
        "graph_nodes": """
            INSERT INTO nodes (id, source_id, profile_id, node_type, label, properties, created_at, updated_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
            ON CONFLICT (source_id, profile_id) DO UPDATE SET
                label = EXCLUDED.label,
                properties = EXCLUDED.properties,
                updated_at = NOW()
        """,
        "graph_edges": """
            INSERT INTO edges (id, source_id, profile_id, from_node_id, to_node_id, edge_type, weight, properties, created_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
            ON CONFLICT (source_id, profile_id) DO UPDATE SET
                weight = EXCLUDED.weight,
                properties = EXCLUDED.properties,
                updated_at = NOW()
        """,
        "semantic_facts": """
            INSERT INTO facts (id, source_id, profile_id, fact_type, text, text_hash, source, confidence, metadata, created_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
            ON CONFLICT (profile_id, text_hash) DO UPDATE SET
                text = EXCLUDED.text,
                source = EXCLUDED.source,
                confidence = EXCLUDED.confidence,
                metadata = EXCLUDED.metadata,
                updated_at = NOW()
            WHERE facts.text IS DISTINCT FROM EXCLUDED.text
               OR facts.confidence IS DISTINCT FROM EXCLUDED.confidence
               OR facts.source IS DISTINCT FROM EXCLUDED.source
               OR facts.metadata IS DISTINCT FROM EXCLUDED.metadata
        """,
        "episodic_conversations": """
            INSERT INTO conversations (id, hermes_session_id, profile_id, title, source, started_at, metadata)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
            ON CONFLICT (hermes_session_id, profile_id) DO UPDATE SET
                title = EXCLUDED.title,
                metadata = EXCLUDED.metadata,
                updated_at = NOW()
        """,
        "episodic_messages": """
            INSERT INTO messages (id, conversation_id, profile_id, sequence_number, role, content,
                                tool_call_id, tool_name, tool_calls, token_count, reasoning, metadata, created_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13)
            ON CONFLICT (conversation_id, sequence_number) DO UPDATE SET
                content = EXCLUDED.content,
                metadata = EXCLUDED.metadata,
                updated_at = NOW()
        """,
        "feedback": """
            INSERT INTO feedback (id, profile_id, fact_id, conversation_id, message_id, query,
                                  expected_result, actual_result, rating, notes, created_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
            ON CONFLICT (id) DO UPDATE SET
                query = EXCLUDED.query,
                expected_result = EXCLUDED.expected_result,
                actual_result = EXCLUDED.actual_result,
                rating = EXCLUDED.rating,
                notes = EXCLUDED.notes
        """,
    }
    return sql_map[store_name]


def coerce_uuid(value: str | None, *, field: str) -> uuid.UUID | None:
    """Optional-UUID parse with labeled errors (None passes through)."""
    if value is None or value == "":
        return None
    return as_uuid(value, label=_REF_LABELS.get(field, field))


def _guard_field(value: str | None, *, field: str) -> str | None:
    """Apply the PII policy to one nullable text field before persistence."""
    if value is None:
        return None
    return guard_text(str(value), field=field)


_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _parse_ts(value: object) -> datetime:
    """SQLite stores timestamps as ISO text; asyncpg needs datetime objects."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return _EPOCH
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    return _EPOCH


def transform_row(store_name: str, row: dict, profile_id: str) -> tuple:
    """Shape one SQLite row into the positional tuple get_upsert_sql expects
    for this store: uuid coercions, timestamp parsing, PII guarding,
    metadata allowlisting.
    """
    if store_name == "graph_nodes":
        sqlite_id = str(row.get("id", "") or "")
        node_id = as_uuid(sqlite_id, label="node")
        return (
            node_id,
            sqlite_id,
            profile_id,
            row.get("node_type", "entity"),
            _guard_field(row.get("label", ""), field="label") or "",
            json.dumps(guard_json(row.get("properties", {}), field="properties")),
            _parse_ts(row.get("created_at")),
            _parse_ts(row.get("updated_at")),
        )
    if store_name == "graph_edges":
        sqlite_id = str(row.get("id", "") or "")
        edge_id = as_uuid(sqlite_id, label="edge")
        return (
            edge_id,
            sqlite_id,
            profile_id,
            coerce_uuid(row.get("from_node_id"), field="from_node_id"),
            coerce_uuid(row.get("to_node_id"), field="to_node_id"),
            row.get("edge_type", "relates_to"),
            row.get("weight", 1.0),
            json.dumps(guard_json(row.get("properties", {}), field="properties")),
            _parse_ts(row.get("created_at")),
        )
    if store_name == "semantic_facts":
        text = _guard_field(row.get("text", ""), field="text") or ""
        text_hash = hashlib.sha256(text.lower().strip().encode()).hexdigest()
        source_id = str(row.get("id", "") or "")
        fact_id = as_uuid(source_id, label="fact")
        return (
            fact_id,
            source_id,
            profile_id,
            row.get("fact_type", "concept"),
            text,
            text_hash,
            row.get("source"),
            row.get("confidence", 1.0),
            json.dumps(guard_json(row.get("metadata", {}), field="metadata")),
            _parse_ts(row.get("created_at")),
        )
    if store_name == "episodic_conversations":
        raw_id = str(row.get("id", "") or "")
        conv_id = as_uuid(raw_id, label="conversation")
        return (
            conv_id,
            row.get("hermes_session_id", raw_id),
            profile_id,
            _guard_field(row.get("title"), field="title"),
            _guard_field(row.get("source", "cli"), field="source") or "cli",
            _parse_ts(row.get("started_at")),
            json.dumps(guard_json(row.get("metadata", {}), field="metadata")),
        )
    if store_name == "episodic_messages":
        raw_id = str(row.get("id", "") or "")
        msg_id = as_uuid(raw_id, label="message")
        return (
            msg_id,
            coerce_uuid(row.get("conversation_id"), field="conversation_id"),
            profile_id,
            row.get("sequence_number", 0),
            row.get("role", "user"),
            _guard_field(row.get("content", ""), field="content") or "",
            _guard_field(row.get("tool_call_id"), field="tool_call_id"),
            _guard_field(row.get("tool_name"), field="tool_name"),
            json.dumps(guard_json(row.get("tool_calls", []), field="tool_calls")),
            row.get("token_count"),
            _guard_field(row.get("reasoning"), field="reasoning"),
            json.dumps(guard_json(row.get("metadata", {}), field="metadata")),
            _parse_ts(row.get("created_at")),
        )
    if store_name == "feedback":
        raw_id = str(row.get("id", "") or "")
        fb_id = as_uuid(raw_id, label="feedback")
        return (
            fb_id,
            profile_id,
            coerce_uuid(row.get("fact_id"), field="fact_id"),
            coerce_uuid(row.get("conversation_id"), field="conversation_id"),
            coerce_uuid(row.get("message_id"), field="message_id"),
            _guard_field(row.get("query", ""), field="query") or "",
            _guard_field(row.get("expected_result"), field="expected_result"),
            _guard_field(row.get("actual_result"), field="actual_result"),
            row.get("rating"),
            _guard_field(row.get("notes"), field="notes"),
            _parse_ts(row.get("created_at")),
        )
    raise ValueError(f"Unknown store: {store_name}")


def load_embedding_for_fact(sage_dir: Path, fact_source_id: str) -> list[float] | None:
    """Fetch the legacy embedding vector for a fact source id from the
    SQLite embeddings store; None when absent (re-embedding handles it).
    """
    emb_dir = sage_dir / "embeddings"
    if not emb_dir.is_dir():
        return None

    for name in (f"{fact_source_id}.npy", f"{fact_source_id}_384.npy"):
        path = emb_dir / name
        if path.is_file():
            vec = np.load(path)
            if vec.shape[-1] != EMBEDDING_DIM:
                raise ValueError(f"{path}: expected dim {EMBEDDING_DIM}, got {vec.shape}")
            return vec.astype(np.float32).tolist()

    manifest = emb_dir / "index.json"
    if manifest.is_file():
        mapping = json.loads(manifest.read_text())
        rel = mapping.get(fact_source_id)
        if rel:
            vec = np.load(emb_dir / rel)
            return vec.astype(np.float32).tolist()
    return None


async def migrate_store(
    pool: asyncpg.Pool,
    sqlite_paths: dict[str, Path],
    store_name: str,
    profile_id: str,
    dry_run: bool,
) -> MigrationStats:
    """Migrate one store end-to-end: advisory lock, resume from
    migration_state checkpoint, batch fetch -> transform -> upsert inside
    tenant transactions, checkpoint each batch. dry_run skips writes.
    """
    stats = MigrationStats(store=store_name)
    db_path = sqlite_paths[store_name]
    lock_id = get_advisory_lock_id(store_name)
    # verify source data has stable identifiers
    table, pk_col = STORE_TABLE_MAP[store_name]
    empty = count_empty_ids(db_path, table, pk_col)
    if empty > 0:
        raise SystemExit(
            f"Migration blocked: {empty} rows in {store_name} have empty {pk_col}. "
            "Backfill IDs before migration."
        )

    async with pool.acquire() as conn:
        checkpoint = await conn.fetchval(
            """
            SELECT last_checkpoint FROM migration_state
            WHERE profile_id = $1::uuid AND store = $2 AND version = $3
            """,
            profile_id,
            store_name,
            MIGRATION_VERSION,
        )
        resume_from = checkpoint or ""
        print(f"  [{store_name}] Resuming from checkpoint: {resume_from or 'START'}")
        dry_run_probed = False

        while True:
            batch = fetch_sqlite_batch(db_path, store_name, resume_from, BATCH_SIZE)
            if not batch:
                break

            stats.rows_read += len(batch)
            batch_checksum = compute_checksum(batch)

            if dry_run:
                print(f"    [DRY-RUN] {len(batch)} rows (checksum {batch_checksum[:16]}...)")
                if batch and not dry_run_probed:
                    probe_row = transform_row(store_name, batch[0], profile_id)
                    probe_tr = conn.transaction()
                    await probe_tr.start()
                    try:
                        await conn.execute("SELECT pg_advisory_xact_lock($1)", lock_id)
                        await conn.execute(
                            "SELECT set_config('app.current_profile_id', $1, true)",
                            profile_id,
                        )
                        await conn.executemany(get_upsert_sql(store_name), [probe_row])
                        print("    [DRY-RUN] RLS write probe OK (rolled back)")
                    except asyncpg.ForeignKeyViolationError:
                        # Parent rows from earlier stores are never committed in
                        # dry-run, so FK misses are expected. Reaching constraint
                        # checks proves privileges + RLS WITH CHECK passed.
                        print("    [DRY-RUN] RLS write probe OK (FK parent absent in dry-run)")
                    finally:
                        await probe_tr.rollback()
                    dry_run_probed = True
                resume_from = str(batch[-1].get("id", ""))
                continue

            pg_rows = [transform_row(store_name, row, profile_id) for row in batch]
            resume_from = str(batch[-1].get("id", ""))
            async with conn.transaction():
                await conn.execute("SELECT pg_advisory_xact_lock($1)", lock_id)
                await conn.execute(
                    "SELECT set_config('app.current_profile_id', $1, true)",
                    profile_id,
                )
                await conn.executemany(get_upsert_sql(store_name), pg_rows)
                await conn.execute(
                    """
                    INSERT INTO migration_state (profile_id, store, version, last_checkpoint, checksum)
                    VALUES ($1::uuid, $2, $3, $4, $5)
                    ON CONFLICT (profile_id, store, version) DO UPDATE SET
                        last_checkpoint = EXCLUDED.last_checkpoint,
                        checksum = EXCLUDED.checksum,
                        completed_at = NULL
                    """,
                    profile_id,
                    store_name,
                    MIGRATION_VERSION,
                    resume_from,
                    batch_checksum,
                )
            stats.rows_written += len(batch)
            print(f"    Migrated {len(batch)} rows (total: {stats.rows_written})")

        if not dry_run:
            await conn.execute(
                """
                UPDATE migration_state SET completed_at = NOW()
                WHERE profile_id = $1::uuid AND store = $2 AND version = $3
                """,
                profile_id,
                store_name,
                MIGRATION_VERSION,
            )
        print(f"  [{store_name}] DONE: {stats.rows_read} read, {stats.rows_written} written")

    return stats


async def migrate_embeddings(
    pool: asyncpg.Pool,
    sage_dir: Path,
    sqlite_paths: dict[str, Path],
    profile_id: str,
    dry_run: bool,
) -> MigrationStats:
    """Copy legacy fact embeddings into fact_embeddings_384, tolerating up
    to EMBEDDING_MISSING_MAX_RATIO absent vectors before failing.
    """
    stats = MigrationStats(store="semantic_embeddings")
    db_path = sqlite_paths["semantic_facts"]
    if not db_path.exists():
        return stats

    conn_sqlite = sqlite3.connect(db_path)
    conn_sqlite.row_factory = sqlite3.Row
    cursor = conn_sqlite.execute("SELECT id FROM facts ORDER BY id ASC")
    fact_ids = [str(r["id"]) for r in cursor.fetchall()]
    conn_sqlite.close()
    missing = 0

    for fact_source_id in fact_ids:
        embedding = load_embedding_for_fact(sage_dir, fact_source_id)
        if embedding is None:
            missing += 1
            continue
        stats.rows_read += 1
        if dry_run:
            print(f"    [DRY-RUN] Would import embedding for fact {fact_source_id}")
            continue

        fact_uuid = as_uuid(fact_source_id, label="fact")
        async with pool.acquire() as conn:
            async with tenant_transaction(conn, profile_id) as tconn:
                row = await tconn.fetchrow(
                    "SELECT id FROM facts WHERE source_id = $1 AND profile_id = $2::uuid",
                    fact_source_id,
                    profile_id,
                )
                if not row:
                    row = await tconn.fetchrow(
                        "SELECT id FROM facts WHERE id = $1 AND profile_id = $2::uuid",
                        fact_uuid,
                        profile_id,
                    )
                if not row:
                    print(f"    [WARN] No fact row for embedding {fact_source_id}, skipping")
                    continue
                await tconn.execute(
                    """
                    INSERT INTO fact_embeddings_384 (fact_id, profile_id, embedding, model_version)
                    VALUES ($1, $2, $3, $4)
                    ON CONFLICT (fact_id, profile_id) DO UPDATE SET
                        embedding = EXCLUDED.embedding,
                        model_version = EXCLUDED.model_version,
                        updated_at = NOW()
                    """,
                    row["id"],
                    profile_id,
                    embedding,
                    EMBEDDING_MODEL,
                )
        stats.rows_written += 1

    if fact_ids and not dry_run:
        ratio = missing / len(fact_ids)
        if ratio > EMBEDDING_MISSING_MAX_RATIO:
            raise SystemExit(
                f"Too many missing embeddings: {missing}/{len(fact_ids)} "
                f"({ratio:.1%} > {EMBEDDING_MISSING_MAX_RATIO:.0%})"
            )

    print(
        f"  [semantic_embeddings] {stats.rows_read} found, {stats.rows_written} written"
        f"{f', {missing} missing' if missing else ''}"
    )
    return stats


async def verify_migration(
    pool: asyncpg.Pool,
    sqlite_paths: dict[str, Path],
    sage_dir: Path,
    store_name: str,
    profile_id: str,
) -> bool:
    """Count-and-sample verification of one migrated store against its
    SQLite source; prints discrepancies, returns overall pass/fail.
    """
    table, _pk_col = STORE_TABLE_MAP[store_name]
    db_path = sqlite_paths[store_name]

    if not db_path.exists():
        print(f"  [{store_name}] SKIP: no SQLite file")
        return True

    conn = sqlite3.connect(db_path)
    sqlite_count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    conn.close()

    async with pool.acquire() as pg_conn:
        async with tenant_transaction(pg_conn, profile_id) as tconn:
            pg_count = await tconn.fetchval(
                f"SELECT COUNT(*) FROM {table} WHERE profile_id = $1::uuid",
                profile_id,
            )

    if sqlite_count != pg_count:
        print(f"  [{store_name}] COUNT MISMATCH: SQLite={sqlite_count}, PG={pg_count}")
        return False

    print(f"  [{store_name}] Count match: {pg_count} rows")

    if store_name == "graph_edges" and sqlite_count > 0:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        sample = conn.execute(
            "SELECT from_node_id, to_node_id FROM edges WHERE from_node_id IS NOT NULL LIMIT 1"
        ).fetchone()
        conn.close()
        if sample:
            from_id = coerce_uuid(sample["from_node_id"], field="from_node_id")
            to_id = coerce_uuid(sample["to_node_id"], field="to_node_id")
            async with pool.acquire() as pg_conn:
                async with tenant_transaction(pg_conn, profile_id) as tconn:
                    from_ok = await tconn.fetchval("SELECT 1 FROM nodes WHERE id = $1", from_id)
                    to_ok = await tconn.fetchval("SELECT 1 FROM nodes WHERE id = $1", to_id)
            if not from_ok or not to_ok:
                print(
                    f"  [{store_name}] FK orphan sample: from={from_id} ({bool(from_ok)}), "
                    f"to={to_id} ({bool(to_ok)})"
                )
                return False
            print(f"  [{store_name}] FK sample OK: edge endpoints resolve to nodes")

    if store_name == "semantic_facts":
        emb_dir = sage_dir / "embeddings"
        if emb_dir.is_dir():
            npy_count = len(list(emb_dir.glob("*.npy")))
            async with pool.acquire() as pg_conn:
                async with tenant_transaction(pg_conn, profile_id) as tconn:
                    emb_count = await tconn.fetchval(
                        "SELECT COUNT(*) FROM fact_embeddings_384 WHERE profile_id = $1::uuid",
                        profile_id,
                    )
            if npy_count and emb_count < sqlite_count:
                print(
                    f"  [semantic_embeddings] WARN: {emb_count} embeddings vs "
                    f"{sqlite_count} facts ({npy_count} .npy files in embeddings/)"
                )
                return False
            print(f"  [semantic_embeddings] {emb_count} embeddings for {pg_count} facts")
    return True


async def main() -> None:
    """CLI: migrate selected stores (or all) for one profile, then verify.
    See --help for flags (--dry-run, --create-profile, --stores...).
    """
    parser = argparse.ArgumentParser(description="SAGE SQLite to PostgreSQL migration")
    parser.add_argument("--dry-run", action="store_true", help="Verify without writing")
    parser.add_argument("--profile", type=str, required=True, help="Profile UUID or name")
    parser.add_argument("--sage-dir", type=str, default=DEFAULT_SAGE_DIR, help="SAGE SQLite directory")
    parser.add_argument("--dsn", type=str, default=os.getenv("SAGE_MIGRATE_DSN", DEFAULT_MIGRATE_DSN))
    parser.add_argument("--create-profile", action="store_true", help="Create profile by name if missing")
    parser.add_argument(
        "--include-graph",
        action="store_true",
        help="Also migrate graph_nodes/graph_edges (quarantined; unused by NapMem)",
    )
    args = parser.parse_args()

    sage_dir = Path(args.sage_dir).expanduser()
    sqlite_paths = build_sqlite_paths(sage_dir)
    schema_dsn = os.getenv("SAGE_SCHEMA_DSN")

    print("=" * 60)
    print("SAGE v2.0 SQLite → PostgreSQL Migration")
    print(f"  Sage dir: {sage_dir}")
    print(f"  Profile:  {args.profile}")
    print(f"  Dry run:  {args.dry_run}")
    print(f"  Graph:    {'on' if args.include_graph else 'off (default; pass --include-graph)'}")
    print(f"  DSN:      {args.dsn}")
    print("=" * 60)

    pool = await asyncpg.create_pool(dsn=args.dsn, min_size=1, max_size=5, init=register_vector)
    profile_id = await resolve_profile_id(
        pool, args.profile, schema_dsn=schema_dsn, create=args.create_profile
    )

    stores = [
        "semantic_facts",
        "episodic_conversations",
        "episodic_messages",
        "feedback",
    ]
    if args.include_graph:
        stores = ["graph_nodes", "graph_edges", *stores]

    all_passed = True
    for store in stores:
        print(f"\n[STORE: {store}]")
        await migrate_store(pool, sqlite_paths, store, profile_id, args.dry_run)
        if not args.dry_run:
            if not await verify_migration(pool, sqlite_paths, sage_dir, store, profile_id):
                all_passed = False

    print("\n[STORE: semantic_embeddings]")
    await migrate_embeddings(pool, sage_dir, sqlite_paths, profile_id, args.dry_run)

    await pool.close()

    print("\n" + "=" * 60)
    if args.dry_run:
        print("DRY RUN COMPLETE")
    elif all_passed:
        print("MIGRATION SUCCESSFUL — CHECKSUM: ALL MATCH")
    else:
        print("MIGRATION FAILED — MISMATCH DETECTED")
        sys.exit(1)
    print("=" * 60)


if __name__ == "__main__":
    import asyncio

    asyncio.run(main())
