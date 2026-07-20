"""
Hermes Default Memory Ingestion Script
Ingests Hermes SQLite state.db and §-delimited memory files into SAGE PostgreSQL.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

import asyncpg

from sage_db import tenant_transaction
from sage_guard import guard_json, guard_text

BATCH_SIZE = 500
EMBEDDING_DIM = 384
EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
SECTION_DELIMITER = "\n§\n"
MAX_SECTION_LENGTH = 65536


def _build_session_metadata(row_dict: dict[str, object]) -> str:
    """Build JSON metadata from a SQLite row dict, guarding string values for PII.

    Only string values are passed through guard_text. Non-string values
    (int, float, None) are included as-is since they cannot contain PII patterns.
    Raises ValueError if guard_text returns None (unexpected guard failure).
    """
    out: dict[str, object] = {}
    for k, v in row_dict.items():
        if k in ("id", "started_at", "title", "source"):
            continue
        if isinstance(v, str):
            cleaned = guard_text(v, field=f"metadata.{k}")
            if cleaned is None:
                raise ValueError(f"PII guard returned None for metadata.{k}; value={v!r}")
            out[k] = cleaned
        else:
            out[k] = v
    return json.dumps(out)


def sqlite_dict(row: sqlite3.Row) -> dict:
    """sqlite3.Row -> plain dict (Rows don't support .get())."""
    return dict(row)


def row_get(row: sqlite3.Row, key: str, default=None):
    """Safe column access on a sqlite3.Row: default when the column is absent
    (legacy Hermes DBs differ in schema across versions).
    """
    return sqlite_dict(row).get(key, default)


class SectionParser:
    """Split MEMORY.md-style files on the SECTION_DELIMITER into sections."""

    @staticmethod
    def parse(text: str) -> Iterator[dict]:
        """Yield {content, hash} per section; oversized sections are truncated
        to MAX_SECTION_LENGTH with a warning. Hash = sha256(lower/strip) —
        the same normalization the facts text_hash upsert uses.
        """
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


def backup_sqlite(source_path: str, backup_path: str) -> None:
    """Copy the SQLite source aside before ingest (cheap insurance; the
    ingest itself is read-only on the SQLite side).
    """
    conn = sqlite3.connect(source_path)
    backup = sqlite3.connect(backup_path)
    conn.backup(backup)
    backup.close()
    conn.close()
    print(f"  SQLite backup created: {backup_path}")


class EmbeddingGenerator:
    """Thin sentence-transformers wrapper: lazy model load, one encode API.
    Shared by ingest, the consolidation worker, and the eval harness so
    every embedding in the system comes from the same model+normalization.
    """
    def __init__(self, model_name: str = EMBEDDING_MODEL):
        """Defer model load to first generate() call (import cost ~seconds)."""
        from sentence_transformers import SentenceTransformer  # lazy: heavy optional dependency

        self.model = SentenceTransformer(model_name)
        self.model_version = model_name

    def generate(self, text: str) -> list[float]:
        """Normalized 384-dim embedding for one text."""
        import numpy as np

        embedding = self.model.encode(text, convert_to_numpy=True)
        assert len(embedding) == EMBEDDING_DIM
        assert np.all(np.isfinite(embedding))
        return embedding.tolist()




def _profile_lock_key(profile_id: str) -> int:
    """Convert profile UUID to a signed 64-bit advisory-lock key."""
    return int(uuid.UUID(profile_id).bytes[-8:].hex(), 16) % (2**63)


async def _acquire_profile_lock(conn: asyncpg.Connection, profile_id: str) -> None:
    """Blocking per-profile advisory lock (uuid -> signed 64-bit key) so two
    ingests of the same profile serialize instead of interleaving.
    """
    key = _profile_lock_key(profile_id)
    # xact_lock is auto-released on transaction end (commit or rollback)
    await conn.execute("SELECT pg_advisory_xact_lock($1::bigint)", key)


async def ingest_sessions(sqlite_path: str, profile_id: str, conn: asyncpg.Connection) -> dict[str, str]:
    """Upsert Hermes SQLite sessions as episodic conversations.
    
    Idempotent via source_id mapping; returns {sqlite_session_id ->
    conversation uuid} for the message pass.
    """
    sqlite_conn = sqlite3.connect(sqlite_path)
    sqlite_conn.row_factory = sqlite3.Row
    cursor = sqlite_conn.cursor()
    cursor.execute("SELECT * FROM sessions ORDER BY started_at ASC")

    session_map: dict[str, str] = {}
    batch = []

    for row in cursor:
        hermes_id = row["id"]
        if hermes_id is None or str(hermes_id) == "":
            raise ValueError("Session row has empty id")
        sage_id = str(uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"sage-ingest:{profile_id}:{hermes_id}",
        ))
        session_map[hermes_id] = sage_id
        batch.append({
            "id": sage_id,
            "hermes_session_id": hermes_id,
            "profile_id": profile_id,
            "title": guard_text(row_get(row, "title"), field="title"),
            "source": guard_text(row_get(row, "source", "cli"), field="source") or "cli",
            "started_at": datetime.fromtimestamp(row["started_at"], tz=timezone.utc),
            "metadata": _build_session_metadata(sqlite_dict(row)),
        })

        if len(batch) >= BATCH_SIZE:
            async with tenant_transaction(conn, profile_id) as tconn:
                await tconn.executemany(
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
        async with tenant_transaction(conn, profile_id) as tconn:
            await tconn.executemany(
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


async def ingest_messages(
    sqlite_path: str,
    session_map: dict[str, str],
    profile_id: str,
    conn: asyncpg.Connection,
) -> None:
    """Upsert messages under their mapped conversations, preserving order
    via sequence_number and guarding content through the PII policy.
    """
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
            d = sqlite_dict(msg)
            batch.append({
                "id": str(uuid.uuid4()),
                "conversation_id": sage_conversation_id,
                "profile_id": profile_id,
                "sequence_number": seq,
                "role": msg["role"],
                "content": guard_text(row_get(msg, "content"), field="content"),
                "tool_call_id": guard_text(row_get(msg, "tool_call_id"), field="tool_call_id"),
                "tool_name": guard_text(row_get(msg, "tool_name"), field="tool_name"),
                "tool_calls": json.dumps(
                    guard_json(row_get(msg, "tool_calls", []), field="tool_calls")
                ),
                "token_count": row_get(msg, "token_count"),
                "reasoning": guard_text(row_get(msg, "reasoning"), field="reasoning"),
                "metadata": json.dumps(
                    guard_json(
                        {
                            k: v for k, v in d.items()
                            if k not in ("id", "session_id", "role", "content", "tool_call_id",
                                         "tool_name", "tool_calls", "token_count", "reasoning")
                        },
                        field="metadata",
                    )
                ),
                "created_at": (
                    datetime.fromtimestamp(msg["created_at"], tz=timezone.utc)
                    if row_get(msg, "created_at") else datetime.now(timezone.utc)
                ),
            })

            if len(batch) >= BATCH_SIZE:
                async with tenant_transaction(conn, profile_id) as tconn:
                    await tconn.executemany(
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
            async with tenant_transaction(conn, profile_id) as tconn:
                await tconn.executemany(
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


async def ingest_memory_md(
    file_path: str,
    profile_id: str,
    fact_type: str,
    conn: asyncpg.Connection,
    embedder: EmbeddingGenerator,
) -> int:
    """Ingest a §-delimited memory file: each section becomes one fact of
    the given fact_type, embedded and batch-upserted.
    """
    if not Path(file_path).exists():
        print(f"  [SKIP] File not found: {file_path}")
        return 0

    sections = list(SectionParser.parse(Path(file_path).read_text(encoding="utf-8")))
    batch = []
    for section in sections:
        text = guard_text(section["content"], field="text")
        text_hash = hashlib.sha256(text.lower().strip().encode()).hexdigest()
        batch.append({
            "id": str(uuid.uuid4()),
            "profile_id": profile_id,
            "fact_type": fact_type,
            "text": text,
            "text_hash": text_hash,
            "source": Path(file_path).name,
            "confidence": 1.0,
            "metadata": "{}",
            "embedding": embedder.generate(text),
        })
        if len(batch) >= BATCH_SIZE:
            async with tenant_transaction(conn, profile_id) as tconn:
                await _insert_facts_batch(tconn, batch, embedder.model_version)
            batch = []

    if batch:
        async with tenant_transaction(conn, profile_id) as tconn:
            await _insert_facts_batch(tconn, batch, embedder.model_version)

    print(f"  Ingested {len(sections)} sections from {file_path}")
    return len(sections)


async def _insert_facts_batch(conn: asyncpg.Connection, batch: list[dict], model_version: str) -> None:
    """Upsert facts then embeddings. On a text_hash conflict the pre-existing
    fact id survives, so embedding FKs are re-resolved from the DB before
    insert — using the batch's fresh ids would violate the composite FK and
    abort idempotent re-ingest (review H-1).
    """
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
           OR facts.metadata IS DISTINCT FROM EXCLUDED.metadata
        """,
        [(r["id"], r["profile_id"], r["fact_type"], r["text"], r["text_hash"],
          r["source"], r["confidence"], r["metadata"]) for r in batch],
    )

    # Resolve the surviving fact id per row. On a text_hash conflict the upsert
    # keeps the pre-existing fact id, so the batch's freshly generated r["id"] may
    # not exist in `facts`; using it for the embedding FK would violate
    # (fact_id, profile_id) REFERENCES facts(id, profile_id) and abort the whole
    # batch, breaking idempotent re-ingest (Fable review H-1).
    profile_id = batch[0]["profile_id"]
    hashes = [r["text_hash"] for r in batch]
    id_rows = await conn.fetch(
        "SELECT id, text_hash FROM facts "
        "WHERE profile_id = $1 AND text_hash = ANY($2::text[])",
        profile_id, hashes,
    )
    id_by_hash = {r["text_hash"]: r["id"] for r in id_rows}

    await conn.executemany(
        """
        INSERT INTO fact_embeddings_384 (fact_id, profile_id, embedding, model_version)
        VALUES ($1, $2, $3, $4)
        ON CONFLICT (fact_id, profile_id) DO UPDATE SET
            embedding = EXCLUDED.embedding,
            model_version = EXCLUDED.model_version,
            updated_at = NOW()
        """,
        [(id_by_hash[r["text_hash"]], r["profile_id"], r["embedding"], model_version)
         for r in batch],
    )


async def verify_ingestion(sqlite_path: str, conn: asyncpg.Connection, profile_id: str) -> bool:
    """Post-ingest count reconciliation between SQLite source and Postgres
    per store; returns False (and prints deltas) on mismatch.
    """
    sqlite_conn = sqlite3.connect(sqlite_path)
    sqlite_conn.row_factory = sqlite3.Row

    async with tenant_transaction(conn, profile_id) as tconn:
        sqlite_count = sqlite_conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
        pg_count = await tconn.fetchval(
            "SELECT COUNT(*) FROM conversations WHERE profile_id = $1::uuid", profile_id
        )
        if sqlite_count != pg_count:
            print(f"  [FAIL] Session count mismatch: SQLite={sqlite_count}, PG={pg_count}")
            return False

        sqlite_msg = sqlite_conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        pg_msg = await tconn.fetchval(
            "SELECT COUNT(*) FROM messages WHERE profile_id = $1::uuid", profile_id
        )
        if sqlite_msg != pg_msg:
            print(f"  [FAIL] Message count mismatch: SQLite={sqlite_msg}, PG={pg_msg}")
            return False

        for (session_id,) in sqlite_conn.execute("SELECT id FROM sessions ORDER BY started_at ASC"):
            hermes_order = [
                r["role"]
                for r in sqlite_conn.execute(
                    "SELECT role FROM messages WHERE session_id = ? ORDER BY id ASC",
                    (session_id,),
                )
            ]
            sage_rows = await tconn.fetch(
                """
                SELECT m.role FROM messages m
                JOIN conversations c ON m.conversation_id = c.id
                WHERE c.hermes_session_id = $1 AND m.profile_id = $2::uuid
                ORDER BY m.sequence_number ASC
                """,
                session_id,
                profile_id,
            )
            if hermes_order != [r["role"] for r in sage_rows]:
                print(f"  [FAIL] Message order mismatch for session {session_id}")
                return False

    sqlite_conn.close()
    print(f"  [PASS] Counts match: {pg_count} sessions, {pg_msg} messages, order verified")
    return True


async def main() -> None:
    """CLI: ingest a Hermes SQLite dir (sessions, messages, memory files)
    into one profile, then verify. See --help for flags.
    """
    parser = argparse.ArgumentParser(description="Ingest Hermes default memory into SAGE")
    parser.add_argument("--hermes-db", required=True)
    parser.add_argument("--memories-dir", default="~/.hermes/memories")
    parser.add_argument("--profile-id", required=True, help="SAGE profile UUID")
    parser.add_argument("--dsn", default="postgresql://sage_app@localhost/sage")
    args = parser.parse_args()

    try:
        uuid.UUID(args.profile_id)
    except ValueError:
        raise SystemExit(f"--profile-id must be a UUID, got {args.profile_id!r}")

    hermes_db = Path(args.hermes_db).expanduser()
    memories_dir = Path(args.memories_dir).expanduser()
    profile_id = args.profile_id

    print("=" * 60)
    print("Hermes Default Memory Ingestion")
    print(f"  Hermes DB: {hermes_db}")
    print(f"  Memories:  {memories_dir}")
    print(f"  Profile:   {profile_id}")
    print("=" * 60)

    backup_path = "/tmp/state.db.backup"
    backup_sqlite(str(hermes_db), backup_path)

    pg_conn = await asyncpg.connect(dsn=args.dsn)
    embedder = EmbeddingGenerator()
    ok = False

    try:
        async with pg_conn.transaction():
            await _acquire_profile_lock(pg_conn, profile_id)
            print("\n[1/4] Ingesting sessions...")
            session_map = await ingest_sessions(backup_path, profile_id, pg_conn)

            print("\n[2/4] Ingesting messages...")
            await ingest_messages(backup_path, session_map, profile_id, pg_conn)

            print(f"\n[3/4] Ingesting {memories_dir / 'MEMORY.md'}...")
            await ingest_memory_md(
                str(memories_dir / "MEMORY.md"), profile_id, "agent_memory", pg_conn, embedder
            )

            print(f"\n[4/4] Ingesting {memories_dir / 'USER.md'}...")
            await ingest_memory_md(
                str(memories_dir / "USER.md"), profile_id, "user_profile", pg_conn, embedder
            )

            print("\n[VERIFY] Checking ingestion...")
            ok = await verify_ingestion(backup_path, pg_conn, profile_id)
            if not ok:
                raise RuntimeError("ingestion verification failed")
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
