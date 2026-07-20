"""
Gate 01: Schema Verification
"""
import asyncio
import os
import sys

from helpers import DSN, gate_skip

REQUIRED_EXTENSIONS = ["vector"]
REQUIRED_TABLES = [
    "profiles", "nodes", "edges", "facts", "fact_embeddings_384",
    "conversations", "messages", "message_attachments", "feedback", "migration_state",
    "consolidation_state", "topic_tracks",
]
REQUIRED_INDEXES = [
    "idx_fact_embeddings_384_hnsw",
    "idx_messages_sequence",
    "idx_profiles_api_key_prefix",
]
# FORCE RLS on tenant data; profiles is ENABLE-only (provisioning bypass).
RLS_FORCE_TABLES = [
    "nodes", "edges", "facts", "fact_embeddings_384",
    "conversations", "messages", "message_attachments", "feedback",
    "consolidation_state", "topic_tracks",
]
RLS_ENABLE_ONLY_TABLES = ["profiles"]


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
            # to_regclass, not information_schema.tables: the latter is
            # privilege-filtered, and sage_app intentionally has no grants
            # on profiles (07_roles.sql)
            ok = await conn.fetchval(
                "SELECT to_regclass('public.' || $1) IS NOT NULL", table
            )
            assert ok, f"Table {table} missing"
            print(f"  [OK] Table: {table}")

        for idx in REQUIRED_INDEXES:
            ok = await conn.fetchval("SELECT 1 FROM pg_indexes WHERE indexname = $1", idx)
            assert ok, f"Index {idx} missing"
            print(f"  [OK] Index: {idx}")

        for table in RLS_FORCE_TABLES:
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

        for table in RLS_ENABLE_ONLY_TABLES:
            row = await conn.fetchrow(
                "SELECT relrowsecurity FROM pg_class WHERE relname = $1",
                table,
            )
            assert row and row["relrowsecurity"], f"RLS not enabled on {table}"
            print(f"  [OK] RLS enabled: {table}")

        # pg_attribute, not information_schema.columns: privilege-filtered view
        # hides columns of tables sage_app has no grants on
        ok = await conn.fetchval(
            """
            SELECT 1 FROM pg_attribute
            WHERE attrelid = to_regclass('public.migration_state')
              AND attname = 'profile_id' AND NOT attisdropped
            """
        )
        assert ok, "migration_state.profile_id missing (per-profile checkpoints)"
        print("  [OK] migration_state.profile_id column")

        ok = await conn.fetchval(
            """
            SELECT 1 FROM pg_attribute
            WHERE attrelid = to_regclass('public.facts')
              AND attname = 'status' AND NOT attisdropped
            """
        )
        assert ok, "facts.status missing (NapMem 10_records.sql)"
        print("  [OK] facts.status column (NapMem)")

        ok = await conn.fetchval(
            """
            SELECT 1 FROM pg_attribute
            WHERE attrelid = to_regclass('public.consolidation_state')
              AND attname = 'last_message_id' AND NOT attisdropped
            """
        )
        assert ok, "consolidation_state.last_message_id missing (NapMem 13_checkpoint_message_id.sql)"
        print("  [OK] consolidation_state.last_message_id column (NapMem)")

        for fn in ("lookup_profile_by_name", "profile_exists", "create_sage_profile", "list_profile_ids"):
            ok = await conn.fetchval(
                "SELECT 1 FROM pg_proc p JOIN pg_namespace n ON p.pronamespace = n.oid "
                "WHERE n.nspname = 'public' AND p.proname = $1",
                fn,
            )
            assert ok, f"Function {fn} missing"
            print(f"  [OK] Function: {fn}")

        # 14_napmem_grants.sql — sage_app must reach NapMem tables (not just DDL owner)
        role = await conn.fetchval("SELECT current_user")
        if role == "sage_app":
            await conn.fetchval("SELECT 1 FROM consolidation_state LIMIT 1")
            await conn.fetchval("SELECT 1 FROM topic_tracks LIMIT 1")
            print("  [OK] sage_app SELECT on consolidation_state, topic_tracks")
            ok = await conn.fetchval(
                """
                SELECT has_column_privilege('sage_app', 'profiles', 'profile_doc', 'SELECT')
                   AND has_column_privilege('sage_app', 'profiles', 'profile_doc', 'UPDATE')
                """
            )
            assert ok, "sage_app missing profile_doc column grants (14_napmem_grants.sql)"
            print("  [OK] sage_app profile_doc column grants")

        print("[Gate 01] PASSED")
        return True
    except AssertionError as exc:
        print(f"[Gate 01] FAILED: {exc}")
        return False
    finally:
        await conn.close()


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(verify_schema()) else 1)
