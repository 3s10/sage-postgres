"""
Gate 01: Schema Verification
"""
import asyncio
import os
import sys

from helpers import DSN, gate_skip

REQUIRED_EXTENSIONS = ["vector"]  # pgvector's extension is named "vector"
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
        return not gate_skip("asyncpg not installed")

    try:
        conn = await asyncpg.connect(DSN)
    except Exception as exc:
        return not gate_skip(f"cannot connect ({exc})")

    try:
        for ext in REQUIRED_EXTENSIONS:
            ok = await conn.fetchval("SELECT 1 FROM pg_extension WHERE extname = $1", ext)
            assert ok, f"Extension {ext} missing"
            print(f"  [OK] Extension: {ext}")

        for table in REQUIRED_TABLES:
            # pg_tables is not privilege-filtered; information_schema hides tables
            # sage_app has no grants on (profiles, migration_state — by design)
            ok = await conn.fetchval(
                "SELECT 1 FROM pg_catalog.pg_tables WHERE schemaname = 'public' AND tablename = $1",
                table,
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

        ok = await conn.fetchval(
            """
            SELECT 1 FROM pg_attribute a
            JOIN pg_class c ON a.attrelid = c.oid
            JOIN pg_namespace n ON c.relnamespace = n.oid
            WHERE n.nspname = 'public' AND c.relname = 'migration_state'
              AND a.attname = 'profile_id' AND NOT a.attisdropped
            """
        )
        assert ok, "migration_state.profile_id missing (per-profile checkpoints)"
        print("  [OK] migration_state.profile_id column")

        for fn in ("lookup_profile_by_name", "profile_exists", "create_sage_profile"):
            ok = await conn.fetchval(
                "SELECT 1 FROM pg_proc p JOIN pg_namespace n ON p.pronamespace = n.oid "
                "WHERE n.nspname = 'public' AND p.proname = $1",
                fn,
            )
            assert ok, f"Function {fn} missing"
            print(f"  [OK] Function: {fn}")

        print("[Gate 01] PASSED")
        return True
    except AssertionError as exc:
        print(f"[Gate 01] FAILED: {exc}")
        return False
    finally:
        await conn.close()


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(verify_schema()) else 1)
