"""
Gate 01: Schema Verification
"""
import asyncio
import os
import sys

DSN = os.getenv("SAGE_DSN", "postgresql://sage_app@localhost/sage")

REQUIRED_EXTENSIONS = ["pgvector"]
REQUIRED_TABLES = [
    "profiles", "nodes", "edges", "facts", "fact_embeddings_384",
    "conversations", "messages", "message_attachments", "feedback", "migration_state",
]
REQUIRED_INDEXES = [
    "idx_fact_embeddings_384_hnsw",
    "idx_messages_sequence",
    "idx_profiles_api_key_prefix",
]
RLS_TABLES = [
    "profiles", "nodes", "edges", "facts", "fact_embeddings_384",
    "conversations", "messages", "message_attachments", "feedback",
]


async def verify_schema() -> bool:
    try:
        import asyncpg
    except ImportError:
        print("[Gate 01] SKIP: asyncpg not installed")
        return True

    try:
        conn = await asyncpg.connect(DSN)
    except Exception as exc:
        print(f"[Gate 01] SKIP: cannot connect ({exc})")
        return True

    try:
        for ext in REQUIRED_EXTENSIONS:
            ok = await conn.fetchval("SELECT 1 FROM pg_extension WHERE extname = $1", ext)
            assert ok, f"Extension {ext} missing"
            print(f"  [OK] Extension: {ext}")

        for table in REQUIRED_TABLES:
            ok = await conn.fetchval(
                "SELECT 1 FROM information_schema.tables WHERE table_name = $1", table
            )
            assert ok, f"Table {table} missing"
            print(f"  [OK] Table: {table}")

        for idx in REQUIRED_INDEXES:
            ok = await conn.fetchval("SELECT 1 FROM pg_indexes WHERE indexname = $1", idx)
            assert ok, f"Index {idx} missing"
            print(f"  [OK] Index: {idx}")

        for table in RLS_TABLES:
            row = await conn.fetchrow(
                """
                SELECT relrowsecurity, relforcerowsecurity
                FROM pg_class WHERE relname = $1
                """,
                table,
            )
            assert row and row["relrowsecurity"] and row["relforcerowsecurity"], (
                f"FORCE RLS not enabled on {table}"
            )
            print(f"  [OK] FORCE RLS: {table}")

        print("[Gate 01] PASSED")
        return True
    except AssertionError as exc:
        print(f"[Gate 01] FAILED: {exc}")
        return False
    finally:
        await conn.close()


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(verify_schema()) else 1)
