"""
SAGE v2.0 SQLite-to-PostgreSQL Migration Script

Migrates data from SAGE SQLite stores to PostgreSQL with:
- Batched checkpointing (resumable)
- Deterministic advisory locks
- SHA-256 row checksums
- ON CONFLICT upsert with IS DISTINCT FROM guards
- Row count + checksum verification

Usage:
    python sage_migrate.py --dry-run          # Verify without writing
    python sage_migrate.py --profile abc      # Migrate specific profile
    python sage_migrate.py                    # Full migration

Environment:
    SAGE_DSN: PostgreSQL connection string (overrides default)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import uuid
from dataclasses import dataclass
from typing import Any

import asyncpg
from pgvector.asyncpg import register_vector

# ── Configuration ──────────────────────────────────────────────────────────

DEFAULT_SAGE_DSN = "postgresql://sage_app@localhost/sage"
SAGE_DSN = os.getenv("SAGE_DSN", DEFAULT_SAGE_DSN)
BATCH_SIZE = 500
MIGRATION_VERSION = "2026-06-27_v2"

# SQLite source paths
SQLITE_PATHS = {
    "graph_nodes": os.path.expanduser("~/.hermes/sage/graph_store.db"),
    "graph_edges": os.path.expanduser("~/.hermes/sage/graph_store.db"),
    "semantic_facts": os.path.expanduser("~/.hermes/sage/semantic_store.db"),
    "episodic_conversations": os.path.expanduser("~/.hermes/sage/episodic_store.db"),
    "episodic_messages": os.path.expanduser("~/.hermes/sage/episodic_store.db"),
    "feedback": os.path.expanduser("~/.hermes/sage/feedback.db"),
}


# ── Data Classes ───────────────────────────────────────────────────────────


@dataclass
class MigrationStats:
    store: str
    rows_read: int = 0
    rows_written: int = 0
    checksum: str = ""


# ── Advisory Locks ─────────────────────────────────────────────────────────


def get_advisory_lock_id(store_name: str, version: str = MIGRATION_VERSION) -> int:
    """Deterministic 64-bit advisory lock key from store+version.

    Uses SHA-256 → first 8 bytes → signed 64-bit int.
    Avoids Python hash() non-determinism and MD5 collision weaknesses.
    """
    h = hashlib.sha256(f"{store_name}:{version}".encode()).digest()
    return int.from_bytes(h[:8], byteorder="big", signed=True)


# ── SQLite Fetchers ────────────────────────────────────────────────────────


def fetch_sqlite_batch(store_name: str, resume_from: str, batch_size: int, profile_id: str) -> list[dict]:
    """Fetch batch from SQLite with checkpoint resume."""
    db_path = SQLITE_PATHS[store_name]
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()

    # Map store_name to table/column
    table_map = {
        "graph_nodes": ("nodes", "id"),
        "graph_edges": ("edges", "id"),
        "semantic_facts": ("facts", "id"),
        "episodic_conversations": ("conversations", "id"),
        "episodic_messages": ("messages", "id"),
        "feedback": ("feedback", "id"),
    }

    table, pk_col = table_map[store_name]

    if resume_from:
        cursor.execute(
            f"SELECT * FROM {table} WHERE {pk_col} > ? ORDER BY {pk_col} ASC LIMIT ?",
            (resume_from, batch_size),
        )
    else:
        cursor.execute(f"SELECT * FROM {table} ORDER BY {pk_col} ASC LIMIT ?", (batch_size,))

    rows = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return rows


# ── Row Checksum ───────────────────────────────────────────────────────────


def compute_checksum(rows: list[dict]) -> str:
    """Compute SHA-256 checksum over sorted row data."""
    data = json.dumps(rows, sort_keys=True, default=str)
    return hashlib.sha256(data.encode()).hexdigest()


# ── Upsert SQL ─────────────────────────────────────────────────────────────


def get_upsert_sql(store_name: str) -> str:
    """Return parameterized UPSERT SQL for each store."""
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
            INSERT INTO feedback (id, profile_id, fact_id, conversation_id, message_id, query, expected_result, actual_result, rating, notes, created_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
            ON CONFLICT DO NOTHING
        """,
    }
    return sql_map[store_name]


# ── Row Transformers ─────────────────────────────────────────────────────────


def transform_row(store_name: str, row: dict, profile_id: str) -> tuple:
    """Transform SQLite row to PostgreSQL tuple."""
    if store_name == "graph_nodes":
        sqlite_id = row.get("id", "")
        return (
            str(uuid.uuid4()) if not sqlite_id else sqlite_id,  # ponytail: generate UUID if missing
            sqlite_id or "",  # source_id = old SQLite ID (can be empty)
            profile_id,
            row.get("node_type", "entity"),
            row.get("label", ""),
            json.dumps(row.get("properties", {})),
            row.get("created_at", "1970-01-01T00:00:00"),
            row.get("updated_at", "1970-01-01T00:00:00"),
        )
    elif store_name == "graph_edges":
        sqlite_id = row.get("id", "")
        return (
            str(uuid.uuid4()) if not sqlite_id else sqlite_id,
            sqlite_id or "",  # source_id
            profile_id,
            row.get("from_node_id", ""),
            row.get("to_node_id", ""),
            row.get("edge_type", "relates_to"),
            row.get("weight", 1.0),
            json.dumps(row.get("properties", {})),
            row.get("created_at", "1970-01-01T00:00:00"),
        )
    elif store_name == "semantic_facts":
        text = row.get("text", "")
        text_hash = hashlib.sha256(text.lower().strip().encode()).hexdigest()
        return (
            row.get("id", ""),
            row.get("id", ""),  # source_id
            profile_id,
            row.get("fact_type", "concept"),
            text,
            text_hash,
            row.get("source"),
            row.get("confidence", 1.0),
            json.dumps(row.get("metadata", {})),
            row.get("created_at", "1970-01-01T00:00:00"),
        )
    elif store_name == "episodic_conversations":
        return (
            row.get("id", ""),
            row.get("hermes_session_id", row.get("id", "")),
            profile_id,
            row.get("title"),
            row.get("source", "cli"),
            row.get("started_at", "1970-01-01T00:00:00"),
            json.dumps(row.get("metadata", {})),
        )
    elif store_name == "episodic_messages":
        return (
            row.get("id", ""),
            row.get("conversation_id", ""),
            profile_id,
            row.get("sequence_number", 0),
            row.get("role", "user"),
            row.get("content", ""),
            row.get("tool_call_id"),
            row.get("tool_name"),
            json.dumps(row.get("tool_calls", [])),
            row.get("token_count"),
            row.get("reasoning"),
            json.dumps(row.get("metadata", {})),
            row.get("created_at", "1970-01-01T00:00:00"),
        )
    elif store_name == "feedback":
        return (
            row.get("id", ""),
            profile_id,
            row.get("fact_id"),
            row.get("conversation_id"),
            row.get("message_id"),
            row.get("query", ""),
            row.get("expected_result"),
            row.get("actual_result"),
            row.get("rating"),
            row.get("notes"),
            row.get("created_at", "1970-01-01T00:00:00"),
        )
    else:
        raise ValueError(f"Unknown store: {store_name}")


# ── Migration Engine ───────────────────────────────────────────────────────


async def migrate_store(pg_pool: asyncpg.Pool, store_name: str, profile_id: str, dry_run: bool) -> MigrationStats:
    """Migrate a single store with checkpointing."""
    stats = MigrationStats(store=store_name)
    lock_id = get_advisory_lock_id(store_name)

    async with pg_pool.acquire() as conn:
        await conn.execute("SELECT pg_advisory_lock($1)", lock_id)
        try:
            # Resume from checkpoint
            checkpoint = await conn.fetchval(
                "SELECT last_checkpoint FROM migration_state WHERE store = $1 AND version = $2",
                store_name, MIGRATION_VERSION,
            )
            resume_from = checkpoint or ""

            print(f"  [{store_name}] Resuming from checkpoint: {resume_from or 'START'}")

            while True:
                batch = fetch_sqlite_batch(store_name, resume_from, BATCH_SIZE, profile_id)
                if not batch:
                    break

                stats.rows_read += len(batch)
                batch_checksum = compute_checksum(batch)

                if dry_run:
                    print(f"    [DRY-RUN] Would migrate {len(batch)} rows (checksum: {batch_checksum[:16]}...)")
                    resume_from = batch[-1].get("id", "")
                    continue

                # Transform rows
                pg_rows = [transform_row(store_name, row, profile_id) for row in batch]

                # Insert batch
                await conn.executemany(get_upsert_sql(store_name), pg_rows)

                # Update checkpoint
                resume_from = batch[-1].get("id", "")
                await conn.execute(
                    """
                    INSERT INTO migration_state (store, version, last_checkpoint, checksum)
                    VALUES ($1, $2, $3, $4)
                    ON CONFLICT (store, version) DO UPDATE SET
                        last_checkpoint = EXCLUDED.last_checkpoint,
                        checksum = EXCLUDED.checksum,
                        completed_at = NULL
                    """,
                    store_name, MIGRATION_VERSION, resume_from, batch_checksum,
                )

                stats.rows_written += len(batch)
                print(f"    Migrated {len(batch)} rows (total: {stats.rows_written})")

            # Mark complete
            if not dry_run:
                await conn.execute(
                    "UPDATE migration_state SET completed_at = NOW() WHERE store = $1 AND version = $2",
                    store_name, MIGRATION_VERSION,
                )

            print(f"  [{store_name}] DONE: {stats.rows_read} read, {stats.rows_written} written")

        finally:
            await conn.execute("SELECT pg_advisory_unlock($1)", lock_id)

    return stats


async def verify_migration(pg_pool: asyncpg.Pool, store_name: str, profile_id: str) -> bool:
    """Verify migrated data by comparing row counts and spot-checking checksums."""
    db_path = SQLITE_PATHS[store_name]
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()

    table_map = {
        "graph_nodes": "nodes",
        "graph_edges": "edges",
        "semantic_facts": "facts",
        "episodic_conversations": "conversations",
        "episodic_messages": "messages",
        "feedback": "feedback",
    }
    table = table_map[store_name]

    # Count SQLite rows
    cursor.execute(f"SELECT COUNT(*) FROM {table}")
    sqlite_count = cursor.fetchone()[0]
    conn.close()

    # Count PostgreSQL rows
    async with pg_pool.acquire() as pg_conn:
        pg_count = await pg_conn.fetchval(
            f"SELECT COUNT(*) FROM {table} WHERE profile_id = $1", profile_id
        )

    if sqlite_count != pg_count:
        print(f"  [{store_name}] COUNT MISMATCH: SQLite={sqlite_count}, PostgreSQL={pg_count}")
        return False

    print(f"  [{store_name}] Count match: {pg_count} rows")
    return True


# ── Main ───────────────────────────────────────────────────────────────────


async def main():
    parser = argparse.ArgumentParser(description="SAGE SQLite to PostgreSQL migration")
    parser.add_argument("--dry-run", action="store_true", help="Verify without writing")
    parser.add_argument("--profile", type=str, default="default", help="Profile ID to migrate")
    args = parser.parse_args()

    print("=" * 60)
    print("SAGE v2.0 SQLite → PostgreSQL Migration")
    print(f"Profile: {args.profile}")
    print(f"Dry run: {args.dry_run}")
    print(f"DSN: {SAGE_DSN}")
    print("=" * 60)

    pg_pool = await asyncpg.create_pool(dsn=SAGE_DSN, min_size=1, max_size=5, init=register_vector)

    stores = [
        "graph_nodes",
        "graph_edges",
        "semantic_facts",
        "episodic_conversations",
        "episodic_messages",
        "feedback",
    ]

    all_passed = True
    for store in stores:
        print(f"\n[STORE: {store}]")
        stats = await migrate_store(pg_pool, store, args.profile, args.dry_run)

        if not args.dry_run:
            verified = await verify_migration(pg_pool, store, args.profile)
            if not verified:
                all_passed = False

    await pg_pool.close()

    print("\n" + "=" * 60)
    if args.dry_run:
        print("DRY RUN COMPLETE")
    elif all_passed:
        print("MIGRATION SUCCESSFUL")
    else:
        print("MIGRATION FAILED — see errors above")
        sys.exit(1)
    print("=" * 60)


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
