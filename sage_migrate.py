#!/usr/bin/env python3
"""
SAGE v1.0 (SQLite) → v2.0 (PostgreSQL) Migration Script
PRD v1.3 §9: Single-pass, no-resume, dry-run + checksums

ponytail: One file. argparse for CLI. No external ORM.
Reads: ~/.hermes/sage/*.db + *.npy (embeddings)
Writes: PostgreSQL via asyncpg
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sqlite3
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import asyncpg
import numpy as np

# Default paths
DEFAULT_SAGE_DIR = Path.home() / ".hermes" / "sage"
DEFAULT_DSN = os.getenv("SAGE_DSN", "postgresql://sage_app:***@localhost/sage_memory")
DEFAULT_PROFILE = os.getenv("SAGE_PROFILE", "default")


@dataclass
class MigrationStats:
    table: str
    sqlite_rows: int = 0
    postgres_rows: int = 0
    checksum_match: bool = False
    errors: list[str] = None

    def __post_init__(self):
        if self.errors is None:
            self.errors = []


def _row_checksum(row: tuple[Any, ...]) -> str:
    """SHA-256 of canonical JSON representation."""
    # Convert to JSON-serializable form
    clean = []
    for v in row:
        if isinstance(v, (list, tuple)):
            clean.append(list(v))
        elif isinstance(v, bytes):
            clean.append(v.hex())
        elif v is None:
            clean.append(None)
        else:
            clean.append(v)
    canonical = json.dumps(clean, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def _get_sqlite_tables(conn: sqlite3.Connection) -> list[str]:
    """List tables in SQLite database."""
    cursor = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    )
    return [row[0] for row in cursor.fetchall()]


def _get_sqlite_row_count(conn: sqlite3.Connection, table: str) -> int:
    """Count rows in SQLite table."""
    cursor = conn.execute(f"SELECT COUNT(*) FROM {table}")  # table name is safe (from _get_sqlite_tables)
    return cursor.fetchone()[0]


async def _verify_postgres_row_count(
    pg_conn: asyncpg.Connection, table: str, profile_id: str
) -> int:
    """Count rows in PostgreSQL table for given profile."""
    await pg_conn.execute("SET LOCAL app.current_profile = $1", profile_id)
    row = await pg_conn.fetchrow(f"SELECT COUNT(*) FROM {table}")
    return row[0] if row else 0


async def _migrate_table(
    sqlite_conn: sqlite3.Connection,
    pg_pool: asyncpg.Pool,
    table: str,
    columns: list[str],
    profile_id: str,
    dry_run: bool,
    batch_size: int = 500,
) -> MigrationStats:
    """Migrate a single table from SQLite to PostgreSQL."""
    stats = MigrationStats(table=table)
    stats.sqlite_rows = _get_sqlite_row_count(sqlite_conn, table)

    if stats.sqlite_rows == 0:
        print(f"  [{table}] Empty — skipping")
        return stats

    print(f"  [{table}] Migrating {stats.sqlite_rows:,} rows...")

    # Build checksums from SQLite
    sqlite_checksums: set[str] = set()
    col_str = ", ".join(columns)
    cursor = sqlite_conn.execute(f"SELECT {col_str} FROM {table}")
    rows = cursor.fetchall()
    for row in rows:
        sqlite_checksums.add(_row_checksum(row))

    if dry_run:
        print(f"  [{table}] DRY RUN — would insert {len(rows)} rows")
        stats.postgres_rows = len(rows)
        stats.checksum_match = True
        return stats

    # Insert into PostgreSQL in batches
    inserted = 0
    async with pg_pool.acquire() as pg_conn:
        await pg_conn.execute("SET LOCAL app.current_profile = $1", profile_id)

        # Build INSERT statement with ON CONFLICT DO NOTHING for idempotency
        placeholders = ", ".join(f"${i + 1}" for i in range(len(columns)))
        insert_sql = f"INSERT INTO {table} ({col_str}) VALUES ({placeholders}) ON CONFLICT DO NOTHING"

        for i in range(0, len(rows), batch_size):
            batch = rows[i : i + batch_size]
            await pg_conn.executemany(insert_sql, batch)
            inserted += len(batch)

        stats.postgres_rows = inserted

    # Verify checksums match
    async with pg_pool.acquire() as pg_conn:
        await pg_conn.execute("SET LOCAL app.current_profile = $1", profile_id)
        pg_checksums: set[str] = set()
        pg_rows = await pg_conn.fetch(f"SELECT {col_str} FROM {table}")
        for row in pg_rows:
            pg_checksums.add(_row_checksum(tuple(row.values())))

    stats.checksum_match = sqlite_checksums == pg_checksums
    if not stats.checksum_match:
        stats.errors.append(
            f"Checksum mismatch: SQLite={len(sqlite_checksums)}, PG={len(pg_checksums)}"
        )

    return stats


async def migrate_graph_store(
    sqlite_conn: sqlite3.Connection,
    pg_pool: asyncpg.Pool,
    profile_id: str,
    dry_run: bool,
) -> list[MigrationStats]:
    """Migrate GraphStore: nodes + edges."""
    print("\n[Graph Store]")
    stats = []

    # Nodes
    tables = _get_sqlite_tables(sqlite_conn)
    if "nodes" in tables:
        stats.append(
            await _migrate_table(
                sqlite_conn, pg_pool, "nodes",
                ["label", "kind", "source", "profile_id"],
                profile_id, dry_run,
            )
        )
    else:
        print("  [nodes] Table not found in SQLite — skipping")

    # Edges
    if "edges" in tables:
        stats.append(
            await _migrate_table(
                sqlite_conn, pg_pool, "edges",
                ["source_id", "target_id", "relation", "weight", "confidence", "evidence", "profile_id"],
                profile_id, dry_run,
            )
        )
    else:
        print("  [edges] Table not found in SQLite — skipping")

    return stats


async def migrate_semantic_store(
    sage_dir: Path,
    sqlite_conn: sqlite3.Connection,
    pg_pool: asyncpg.Pool,
    profile_id: str,
    dry_run: bool,
) -> list[MigrationStats]:
    """Migrate SemanticStore: facts + embeddings (from NumPy .npy files)."""
    print("\n[Semantic Store]")
    stats = []

    tables = _get_sqlite_tables(sqlite_conn)

    # Facts
    if "facts" in tables:
        fact_stats = await _migrate_table(
            sqlite_conn, pg_pool, "facts",
            ["text", "source", "profile_id"],
            profile_id, dry_run,
        )
        stats.append(fact_stats)
    else:
        print("  [facts] Table not found in SQLite — skipping")
        fact_stats = MigrationStats(table="facts", sqlite_rows=0)

    # Embeddings: stored as .npy files alongside SQLite
    # SAGE v1.0 stores embeddings as numpy arrays keyed by fact_id
    embed_dir = sage_dir / "embeddings"
    if embed_dir.exists():
        embed_files = list(embed_dir.glob("*.npy"))
        print(f"  [embeddings] Found {len(embed_files)} .npy files")

        if not dry_run and embed_files:
            inserted = 0
            async with pg_pool.acquire() as pg_conn:
                await pg_conn.execute("SET LOCAL app.current_profile = $1", profile_id)

                for npy_file in embed_files:
                    try:
                        # filename format: fact_{id}.npy or {id}.npy
                        fact_id_str = npy_file.stem.replace("fact_", "")
                        fact_id = int(fact_id_str)
                        embedding = np.load(npy_file)

                        if embedding.shape != (384,):
                            print(f"    WARN: {npy_file.name} shape {embedding.shape} != (384,) — skipping")
                            continue

                        await pg_conn.execute(
                            """
                            INSERT INTO fact_embeddings_384 (fact_id, profile_id, embedding, model_version)
                            VALUES ($1, $2, $3::vector, $4)
                            ON CONFLICT (fact_id, profile_id) DO NOTHING
                            """,
                            fact_id,
                            profile_id,
                            str(embedding.tolist()),
                            "sentence-transformers/all-MiniLM-L6-v2",
                        )
                        inserted += 1
                    except (ValueError, FileNotFoundError) as e:
                        print(f"    WARN: Failed to load {npy_file.name}: {e}")

            embed_stats = MigrationStats(table="fact_embeddings_384")
            embed_stats.sqlite_rows = len(embed_files)
            embed_stats.postgres_rows = inserted
            stats.append(embed_stats)
            print(f"  [fact_embeddings_384] Inserted {inserted}/{len(embed_files)} embeddings")
        else:
            print(f"  [fact_embeddings_384] DRY RUN — would insert {len(embed_files)} embeddings")
    else:
        print("  [embeddings] Directory not found — skipping (inline embeddings in facts table?)")

    return stats


async def migrate_episodic_store(
    sqlite_conn: sqlite3.Connection,
    pg_pool: asyncpg.Pool,
    profile_id: str,
    dry_run: bool,
) -> list[MigrationStats]:
    """Migrate EpisodicStore: conversations + messages."""
    print("\n[Episodic Store]")
    stats = []
    tables = _get_sqlite_tables(sqlite_conn)

    if "conversations" in tables:
        stats.append(
            await _migrate_table(
                sqlite_conn, pg_pool, "conversations",
                ["id", "title", "profile_id"],
                profile_id, dry_run,
            )
        )
    else:
        print("  [conversations] Table not found — skipping")

    if "messages" in tables:
        stats.append(
            await _migrate_table(
                sqlite_conn, pg_pool, "messages",
                ["conversation_id", "role", "content", "tokens", "model", "profile_id", "timestamp"],
                profile_id, dry_run,
            )
        )
    else:
        print("  [messages] Table not found — skipping")

    return stats


async def migrate_feedback_store(
    sqlite_conn: sqlite3.Connection,
    pg_pool: asyncpg.Pool,
    profile_id: str,
    dry_run: bool,
) -> list[MigrationStats]:
    """Migrate FeedbackLoop: retrieval miss tracking."""
    print("\n[Feedback Store]")
    stats = []
    tables = _get_sqlite_tables(sqlite_conn)

    if "feedback" in tables:
        stats.append(
            await _migrate_table(
                sqlite_conn, pg_pool, "feedback",
                ["query", "missing_node_id", "missing_edge_id", "context", "score_before", "profile_id"],
                profile_id, dry_run,
            )
        )
    else:
        print("  [feedback] Table not found — skipping")

    return stats


async def run_migration(args: argparse.Namespace) -> int:
    """Main migration runner."""
    sage_dir = Path(args.sage_dir)
    dry_run = args.dry_run
    profile_id = args.profile

    print("=" * 60)
    print("SAGE v1.0 → v2.0 Migration")
    print(f"Profile:     {profile_id}")
    print(f"SAGE dir:    {sage_dir}")
    print(f"PostgreSQL:  {args.dsn.split('@')[-1]}")
    print(f"Mode:        {'DRY RUN' if dry_run else 'EXECUTE'}")
    print("=" * 60)

    if not sage_dir.exists():
        print(f"ERROR: SAGE directory not found: {sage_dir}")
        return 1

    # Find SQLite files
    db_files = list(sage_dir.glob("*.db")) + list(sage_dir.glob("*.sqlite")) + list(sage_dir.glob("*.sqlite3"))
    if not db_files:
        print(f"ERROR: No SQLite files found in {sage_dir}")
        return 1

    print(f"\nFound {len(db_files)} SQLite database(s):")
    for dbf in db_files:
        print(f"  {dbf.name}")

    # Connect to PostgreSQL
    print("\nConnecting to PostgreSQL...")
    try:
        pg_pool = await asyncpg.create_pool(
            dsn=args.dsn,
            min_size=1,
            max_size=5,
            command_timeout=60,
        )
        print("  Connected.")
    except Exception as e:
        print(f"ERROR: Could not connect to PostgreSQL: {e}")
        return 1

    # Verify target profile exists (or create it in dry-run)
    async with pg_pool.acquire() as pg_conn:
        existing = await pg_conn.fetchval(
            "SELECT id FROM profiles WHERE id = $1", profile_id
        )
        if not existing:
            if dry_run:
                print(f"  DRY RUN: Would create profile '{profile_id}'")
            else:
                print(f"  Creating profile '{profile_id}'...")
                await pg_conn.execute(
                    "INSERT INTO profiles (id) VALUES ($1) ON CONFLICT DO NOTHING",
                    profile_id,
                )

    all_stats: list[MigrationStats] = []

    # Migrate each SQLite database
    for db_file in db_files:
        print(f"\n{'='*60}")
        print(f"Processing: {db_file.name}")
        print(f"{'='*60}")

        sqlite_conn = sqlite3.connect(str(db_file))
        sqlite_conn.row_factory = sqlite3.Row

        try:
            all_stats.extend(await migrate_graph_store(sqlite_conn, pg_pool, profile_id, dry_run))
            all_stats.extend(await migrate_semantic_store(sage_dir, sqlite_conn, pg_pool, profile_id, dry_run))
            all_stats.extend(await migrate_episodic_store(sqlite_conn, pg_pool, profile_id, dry_run))
            all_stats.extend(await migrate_feedback_store(sqlite_conn, pg_pool, profile_id, dry_run))
        finally:
            sqlite_conn.close()

    await pg_pool.close()

    # Report
    print(f"\n{'='*60}")
    print("MIGRATION REPORT")
    print(f"{'='*60}")

    total_sqlite = 0
    total_postgres = 0
    all_ok = True

    for stat in all_stats:
        status = "✓" if stat.checksum_match and not stat.errors else "✗"
        if stat.errors:
            all_ok = False
        print(f"  [{status}] {stat.table:30} SQLite: {stat.sqlite_rows:6,}  →  PG: {stat.postgres_rows:6,}")
        for err in stat.errors:
            print(f"      ERROR: {err}")
        total_sqlite += stat.sqlite_rows
        total_postgres += stat.postgres_rows

    print(f"\n  TOTAL: {total_sqlite:,} rows read from SQLite")
    print(f"  TOTAL: {total_postgres:,} rows written to PostgreSQL")
    print(f"  CHECKSUM: {'ALL MATCH' if all_ok else 'MISMATCH DETECTED'}")
    print(f"  MODE: {'DRY RUN' if dry_run else 'EXECUTED'}")
    print(f"{'='*60}")

    return 0 if all_ok or dry_run else 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description="SAGE v1.0 (SQLite) → v2.0 (PostgreSQL) Migration",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Dry run first
  python3 sage_migrate.py --dry-run --sage-dir ~/.hermes/sage

  # Execute migration
  python3 sage_migrate.py --sage-dir ~/.hermes/sage --profile production

  # Specify custom PostgreSQL DSN
  python3 sage_migrate.py --dsn postgresql://sage_app:***@r740/sage_memory
        """,
    )
    parser.add_argument(
        "--sage-dir",
        type=str,
        default=str(DEFAULT_SAGE_DIR),
        help="Directory containing SAGE SQLite databases and embeddings",
    )
    parser.add_argument(
        "--dsn",
        type=str,
        default=DEFAULT_DSN,
        help="PostgreSQL connection string",
    )
    parser.add_argument(
        "--profile",
        type=str,
        default=DEFAULT_PROFILE,
        help="Profile ID to migrate (default: 'default')",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Count rows and checksums but do not write to PostgreSQL",
    )
    args = parser.parse_args()

    return asyncio.run(run_migration(args))


if __name__ == "__main__":
    sys.exit(main())
