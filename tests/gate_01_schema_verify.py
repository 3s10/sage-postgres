"""
Gate 01: Schema Verification
Verify all tables, indexes, extensions, and constraints exist.
"""
import asyncio
import asyncpg
import os
import sys

DSN = os.getenv("SAGE_DSN", "postgresql://sage_app@localhost/sage")

REQUIRED_EXTENSIONS = ["pgvector"]
REQUIRED_TABLES = [
    "profiles", "nodes", "edges", "facts", "fact_embeddings_384",
    "conversations", "messages", "message_attachments", "feedback", "migration_state"
]
REQUIRED_INDEXES = [
    "idx_fact_embeddings_384_hnsw",
    "idx_messages_sequence",
    "idx_profiles_api_key_prefix",
]

async def verify_schema():
    conn = await asyncpg.connect(DSN)
    try:
        # Extensions
        for ext in REQUIRED_EXTENSIONS:
            result = await conn.fetchval("SELECT 1 FROM pg_extension WHERE extname = $1", ext)
            assert result, f"Extension {ext} missing"
            print(f"  [OK] Extension: {ext}")

        # Tables
        for table in REQUIRED_TABLES:
            result = await conn.fetchval(
                "SELECT 1 FROM information_schema.tables WHERE table_name = $1", table
            )
            assert result, f"Table {table} missing"
            print(f"  [OK] Table: {table}")

        # Indexes
        for idx in REQUIRED_INDEXES:
            result = await conn.fetchval("SELECT 1 FROM pg_indexes WHERE indexname = $1", idx)
            assert result, f"Index {idx} missing"
            print(f"  [OK] Index: {idx}")

        # RLS enabled
        for table in ["profiles", "nodes", "edges", "facts", "fact_embeddings_384",
                       "conversations", "messages", "message_attachments", "feedback"]:
            result = await conn.fetchval(
                "SELECT relrowsecurity FROM pg_class WHERE relname = $1", table
            )
            assert result, f"RLS not enabled on {table}"
            print(f"  [OK] RLS: {table}")

        print("\n[GATE 01] PASSED")
        return True
    except AssertionError as e:
        print(f"\n[GATE 01] FAILED: {e}")
        return False
    finally:
        await conn.close()

if __name__ == "__main__":
    ok = asyncio.run(verify_schema())
    sys.exit(0 if ok else 1)
