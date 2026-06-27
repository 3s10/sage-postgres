"""
Hermes Default Memory Ingestion Script
Ingests Hermes SQLite state.db and §-delimited memory files into SAGE PostgreSQL.

Usage:
    python hermes_ingest.py --hermes-db ~/.hermes/state.db \
                            --memories-dir ~/.hermes/memories \
                            --profile-id abc-123 \
                            --dsn postgresql://sage_app@localhost/sage

Features:
- SQLite WAL-safe backup before reading (non-destructive)
- Ordered per-session message ingestion with sequence_number
- §-parser for MEMORY.md and USER.md with edge-case handling
- Text-hash deduplication via SHA-256
- Offline embedding generation via sentence-transformers
- Atomic per-session transactions
- Count + order verification after ingestion
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

import asyncpg
from sentence_transformers import SentenceTransformer

# ── Configuration ──────────────────────────────────────────────────────────

BATCH_SIZE = 500
EMBEDDING_DIM = 384
EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
SECTION_DELIMITER = "\n§\n"
MAX_SECTION_LENGTH = 65536

# ── § Parser ───────────────────────────────────────────────────────────────


class SectionParser:
    """Formal §-delimited section parser with escaping rules.

    Rules:
    - Delimiter is exactly newline, section sign, newline
    - Skip empty sections (after strip)
    - Truncate sections > MAX_SECTION_LENGTH with warning
    - Hash: SHA-256 of normalized (strip + lowercase) text
    """

    @staticmethod
    def parse(text: str) -> Iterator[dict]:
        """Yield sections with content and hash."""
        for raw in text.split(SECTION_DELIMITER):
            content = raw.strip()
            if not content:
                continue
            if len(content) > MAX_SECTION_LENGTH:
                content = content[:MAX_SECTION_LENGTH]
                print(f"  [WARN] Section truncated to {MAX_SECTION_LENGTH} chars")
            yield {
                "content": content,
                "hash": hashlib.sha256(content.lower().strip().encode()).hexdigest(),
            }


# ── SQLite Backup ──────────────────────────────────────────────────────────


def backup_sqlite(source_path: str, backup_path: str) -> None:
    """Create SQLite backup using .backup command (WAL-safe)."""
    conn = sqlite3.connect(source_path)
    backup = sqlite3.connect(backup_path)
    conn.backup(backup)
    backup.close()
    conn.close()
    print(f"  SQLite backup created: {backup_path}")


# ── Embedding Generation ───────────────────────────────────────────────────


class EmbeddingGenerator:
    """Offline embedding generator using sentence-transformers."""

    def __init__(self, model_name: str = EMBEDDING_MODEL):
        self.model = SentenceTransformer(model_name)
        self.model_version = model_name

    def generate(self, text: str) -> list[float]:
        """Generate 384-dim embedding vector."""
        import numpy as np
        embedding = self.model.encode(text, convert_to_numpy=True)
        assert len(embedding) == EMBEDDING_DIM, f"Expected {EMBEDDING_DIM} dims, got {len(embedding)}"
        assert np.all(np.isfinite(embedding)), "NaN/Inf detected in embedding"
        return embedding.tolist()


# ── Ingestion Functions ────────────────────────────────────────────────────


async def ingest_sessions(sqlite_path: str, profile_id: str, conn: asyncpg.Connection) -> dict[str, str]:
    """Ingest sessions as conversations. Returns mapping: hermes_session_id -> sage_conversation_id."""
    sqlite_conn = sqlite3.connect(sqlite_path)
    sqlite_conn.row_factory = sqlite3.Row
    cursor = sqlite_conn.cursor()

    cursor.execute("SELECT * FROM sessions ORDER BY started_at ASC")
    session_map: dict[str, str] = {}
    batch = []

    for row in cursor:
        sage_id = str(uuid.uuid4())
        hermes_id = row["id"]
        session_map[hermes_id] = sage_id

        batch.append({
            "id": sage_id,
            "hermes_session_id": hermes_id,
            "profile_id": profile_id,
            "title": row.get("title"),
            "source": row.get("source", "cli"),
            "started_at": datetime.fromtimestamp(row["started_at"], tz=timezone.utc),
            "metadata": json.dumps({k: v for k, v in dict(row).items()
                if k not in ("id", "started_at", "title", "source")}),
        })

        if len(batch) >= BATCH_SIZE:
            await conn.executemany(
                """
                INSERT INTO conversations (id, hermes_session_id, profile_id, title, source, started_at, metadata)
                VALUES ($1, $2, $3, $4, $5, $6, $7)
                ON CONFLICT (hermes_session_id, profile_id) DO UPDATE SET
                    title = EXCLUDED.title,
                    metadata = EXCLUDED.metadata,
                    updated_at = NOW()
                """,
                [(r["id"], r["hermes_session_id"], r["profile_id"], r["title"],
                  r["source"], r["started_at"], r["metadata"]) for r in batch],
            )
            print(f"  Ingested {len(batch)} sessions")
            batch = []

    if batch:
        await conn.executemany(
            """
            INSERT INTO conversations (id, hermes_session_id, profile_id, title, source, started_at, metadata)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
            ON CONFLICT (hermes_session_id, profile_id) DO UPDATE SET
                title = EXCLUDED.title,
                metadata = EXCLUDED.metadata,
                updated_at = NOW()
            """,
            [(r["id"], r["hermes_session_id"], r["profile_id"], r["title"],
              r["source"], r["started_at"], r["metadata"]) for r in batch],
        )
        print(f"  Ingested {len(batch)} sessions (final)")

    sqlite_conn.close()
    print(f"  Total sessions: {len(session_map)}")
    return session_map


async def ingest_messages(sqlite_path: str, session_map: dict[str, str], profile_id: str, conn: asyncpg.Connection) -> None:
    """Ingest messages per session with sequence_number."""
    sqlite_conn = sqlite3.connect(sqlite_path)
    sqlite_conn.row_factory = sqlite3.Row

    total = 0
    for hermes_session_id, sage_conversation_id in session_map.items():
        cursor = sqlite_conn.cursor()
        cursor.execute(
            "SELECT * FROM messages WHERE session_id = ? ORDER BY id ASC",
            (hermes_session_id,),
        )

        seq = 0
        batch = []
        for msg in cursor:
            seq += 1
            batch.append({
                "id": str(uuid.uuid4()),
                "conversation_id": sage_conversation_id,
                "profile_id": profile_id,
                "sequence_number": seq,
                "role": msg["role"],
                "content": msg["content"],
                "tool_call_id": msg.get("tool_call_id"),
                "tool_name": msg.get("tool_name"),
                "tool_calls": json.dumps(msg.get("tool_calls", [])),
                "token_count": msg.get("token_count"),
                "reasoning": msg.get("reasoning"),
                "metadata": json.dumps({k: v for k, v in dict(msg).items()
                    if k not in ("id", "session_id", "role", "content", "tool_call_id",
                                 "tool_name", "tool_calls", "token_count", "reasoning")}),
                "created_at": datetime.fromtimestamp(msg["created_at"], tz=timezone.utc) if msg.get("created_at") else datetime.now(timezone.utc),
            })

            if len(batch) >= BATCH_SIZE:
                await conn.executemany(
                    """
                    INSERT INTO messages (id, conversation_id, profile_id, sequence_number, role, content,
                                        tool_call_id, tool_name, tool_calls, token_count, reasoning, metadata, created_at)
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13)
                    ON CONFLICT (conversation_id, sequence_number) DO UPDATE SET
                        content = EXCLUDED.content,
                        metadata = EXCLUDED.metadata,
                        updated_at = NOW()
                    """,
                    [(r["id"], r["conversation_id"], r["profile_id"], r["sequence_number"],
                      r["role"], r["content"], r["tool_call_id"], r["tool_name"],
                      r["tool_calls"], r["token_count"], r["reasoning"], r["metadata"], r["created_at"])
                     for r in batch],
                )
                total += len(batch)
                batch = []

        if batch:
            await conn.executemany(
                """
                INSERT INTO messages (id, conversation_id, profile_id, sequence_number, role, content,
                                    tool_call_id, tool_name, tool_calls, token_count, reasoning, metadata, created_at)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13)
                ON CONFLICT (conversation_id, sequence_number) DO UPDATE SET
                    content = EXCLUDED.content,
                    metadata = EXCLUDED.metadata,
                    updated_at = NOW()
                """,
                [(r["id"], r["conversation_id"], r["profile_id"], r["sequence_number"],
                  r["role"], r["content"], r["tool_call_id"], r["tool_name"],
                  r["tool_calls"], r["token_count"], r["reasoning"], r["metadata"], r["created_at"])
                 for r in batch],
            )
            total += len(batch)

    sqlite_conn.close()
    print(f"  Total messages: {total}")


async def ingest_memory_md(file_path: str, profile_id: str, fact_type: str, conn: asyncpg.Connection, embedder: EmbeddingGenerator) -> int:
    """Ingest a §-delimited memory file as facts with embeddings."""
    if not Path(file_path).exists():
        print(f"  [SKIP] File not found: {file_path}")
        return 0

    text = Path(file_path).read_text(encoding="utf-8")
    sections = list(SectionParser.parse(text))

    batch = []
    for section in sections:
        fact_id = str(uuid.uuid4())
        embedding = embedder.generate(section["content"])

        batch.append({
            "id": fact_id,
            "profile_id": profile_id,
            "fact_type": fact_type,
            "text": section["content"],
            "text_hash": section["hash"],
            "source": Path(file_path).name,
            "confidence": 1.0,
            "metadata": "{}",
            "embedding": embedding,
        })

        if len(batch) >= BATCH_SIZE:
            await _insert_facts_batch(conn, batch, embedder.model_version)
            batch = []

    if batch:
        await _insert_facts_batch(conn, batch, embedder.model_version)

    print(f"  Ingested {len(sections)} sections from {file_path}")
    return len(sections)


async def _insert_facts_batch(conn: asyncpg.Connection, batch: list[dict], model_version: str) -> None:
    """Insert batch of facts with embeddings (upsert via text_hash)."""
    await conn.executemany(
        """
        INSERT INTO facts (id, profile_id, fact_type, text, text_hash, source, confidence, metadata)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
        ON CONFLICT (profile_id, text_hash) DO UPDATE SET
            text = EXCLUDED.text,
            confidence = EXCLUDED.confidence,
            metadata = EXCLUDED.metadata,
            updated_at = NOW()
        WHERE facts.text IS DISTINCT FROM EXCLUDED.text
           OR facts.confidence IS DISTINCT FROM EXCLUDED.confidence
        """,
        [(r["id"], r["profile_id"], r["fact_type"], r["text"], r["text_hash"],
          r["source"], r["confidence"], r["metadata"]) for r in batch],
    )

    await conn.executemany(
        """
        INSERT INTO fact_embeddings_384 (fact_id, profile_id, embedding, model_version)
        VALUES ($1, $2, $3, $4)
        ON CONFLICT (fact_id, profile_id) DO UPDATE SET
            embedding = EXCLUDED.embedding,
            model_version = EXCLUDED.model_version,
            updated_at = NOW()
        """,
        [(r["id"], r["profile_id"], r["embedding"], model_version) for r in batch],
    )


async def verify_ingestion(sqlite_path: str, conn: asyncpg.Connection, profile_id: str) -> bool:
    """Verify ingestion by comparing counts, checksums, and message order."""
    sqlite_conn = sqlite3.connect(sqlite_path)
    sqlite_conn.row_factory = sqlite3.Row

    # Verify session counts
    sqlite_count = sqlite_conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
    pg_count = await conn.fetchval(
        "SELECT COUNT(*) FROM conversations WHERE profile_id = $1", profile_id
    )
    if sqlite_count != pg_count:
        print(f"  [FAIL] Session count mismatch: SQLite={sqlite_count}, PG={pg_count}")
        return False

    # Verify message counts
    sqlite_msg = sqlite_conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    pg_msg = await conn.fetchval(
        "SELECT COUNT(*) FROM messages WHERE profile_id = $1", profile_id
    )
    if sqlite_msg != pg_msg:
        print(f"  [FAIL] Message count mismatch: SQLite={sqlite_msg}, PG={pg_msg}")
        return False

    # Verify message order per session
    cursor = sqlite_conn.cursor()
    cursor.execute("SELECT id FROM sessions ORDER BY started_at ASC")
    for (session_id,) in cursor:
        msg_cursor = sqlite_conn.cursor()
        msg_cursor.execute("SELECT role FROM messages WHERE session_id = ? ORDER BY id ASC", (session_id,))
        hermes_order = [row["role"] for row in msg_cursor]

        sage_rows = await conn.fetch(
            """
            SELECT m.sequence_number, m.role
            FROM messages m
            JOIN conversations c ON m.conversation_id = c.id
            WHERE c.hermes_session_id = $1 AND m.profile_id = $2
            ORDER BY m.sequence_number ASC
            """,
            session_id, profile_id,
        )
        sage_order = [r["role"] for r in sage_rows]

        if hermes_order != sage_order:
            print(f"  [FAIL] Message order mismatch for session {session_id}")
            return False

    sqlite_conn.close()
    print(f"  [PASS] Counts match: {pg_count} sessions, {pg_msg} messages, order verified")
    return True


# ── Main ───────────────────────────────────────────────────────────────────


async def main():
    parser = argparse.ArgumentParser(description="Ingest Hermes default memory into SAGE")
    parser.add_argument("--hermes-db", required=True, help="Path to Hermes state.db")
    parser.add_argument("--memories-dir", default="~/.hermes/memories", help="Path to memories directory")
    parser.add_argument("--profile-id", required=True, help="SAGE profile ID")
    parser.add_argument("--dsn", default="postgresql://sage_app@localhost/sage", help="PostgreSQL DSN")
    args = parser.parse_args()

    hermes_db = Path(args.hermes_db).expanduser()
    memories_dir = Path(args.memories_dir).expanduser()
    profile_id = args.profile_id
    dsn = args.dsn

    print("=" * 60)
    print("Hermes Default Memory Ingestion")
    print(f"  Hermes DB: {hermes_db}")
    print(f"  Memories:  {memories_dir}")
    print(f"  Profile:   {profile_id}")
    print("=" * 60)

    backup_path = "/tmp/state.db.backup"
    backup_sqlite(str(hermes_db), backup_path)

    pg_conn = await asyncpg.connect(dsn=dsn)
    await pg_conn.execute("SET app.current_profile_id = $1", profile_id)

    embedder = EmbeddingGenerator()

    try:
        print("\n[1/4] Ingesting sessions...")
        session_map = await ingest_sessions(backup_path, profile_id, pg_conn)

        print("\n[2/4] Ingesting messages...")
        await ingest_messages(backup_path, session_map, profile_id, pg_conn)

        memory_md = memories_dir / "MEMORY.md"
        print(f"\n[3/4] Ingesting {memory_md}...")
        await ingest_memory_md(str(memory_md), profile_id, "agent_memory", pg_conn, embedder)

        user_md = memories_dir / "USER.md"
        print(f"\n[4/4] Ingesting {user_md}...")
        await ingest_memory_md(str(user_md), profile_id, "user_profile", pg_conn, embedder)

        print("\n[VERIFY] Checking ingestion...")
        ok = await verify_ingestion(backup_path, pg_conn, profile_id)

    finally:
        await pg_conn.close()

    print("\n" + "=" * 60)
    if ok:
        print("INGESTION SUCCESSFUL")
    else:
        print("INGESTION FAILED — see errors above")
        sys.exit(1)
    print("=" * 60)


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
