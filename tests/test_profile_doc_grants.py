"""R7-S1: profiles column grants actually permit the Phase 3 queries.

The regression these tests exist for
------------------------------------
`07_roles.sql` revokes SELECT on `profiles` from `sage_app` so the API role
cannot read `api_key_hash`. `14_napmem_grants.sql` restores narrow access:

    GRANT SELECT (profile_doc, profile_doc_updated_at) ON profiles TO sage_app;

That is not enough. PostgreSQL checks column privileges against **every**
column a statement references, including ones that appear only in a WHERE
clause. Every Phase 3 query filters by `id`, so all three shipped paths failed
with `permission denied for table profiles`:

  * ``GET /api/v1/profile/doc``
  * the worker's profile-doc read  (``sage_consolidate.py:512``)
  * the worker's profile-doc write (``sage_consolidate.py:544``)

Nothing caught it because no test exercised those paths against a real
database as `sage_app` — the existing client-side profile-doc test mocks the
HTTP call and passes either way.

These tests are therefore **integration-only by design**. A mocked version
would reproduce exactly the blind spot that let this ship. They skip without
`SAGE_TEST_DSN`, and a skip here means the regression is unverified.
"""
from __future__ import annotations

import os
import uuid

import asyncpg
import pytest

os.environ.setdefault("SAGE_DSN", "postgresql://sage_app@localhost/sage")


def _app_dsn() -> str:
    """DSN for the *application* role — the one whose grants are under test.

    Deliberately not SAGE_SCHEMA_DSN: that is a superuser and would pass every
    assertion in this file regardless of whether the grant exists.
    """
    dsn = os.environ.get("SAGE_TEST_DSN")
    if not dsn:
        pytest.skip("requires SAGE_TEST_DSN (must be the sage_app role)")
    return dsn


# ── The three shipped paths that were broken ───────────────────────────────


def test_profile_doc_endpoint_returns_200(client, auth_headers):
    """GET /api/v1/profile/doc must not 500.

    This is the test whose absence let R7-S1 ship. Before the fix it returns
    500 with `{"detail": "Service unavailable"}` because the underlying
    SELECT trips the column-privilege check.
    """
    resp = client.get("/api/v1/profile/doc", headers=auth_headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "profile_doc" in body and "updated_at" in body


@pytest.mark.asyncio
async def test_worker_can_read_profile_doc_filtered_by_id(auth_headers):
    """The worker's read path: SELECT ... FROM profiles WHERE id = $1."""
    conn = await asyncpg.connect(_app_dsn())
    try:
        pid = str(uuid.uuid4())
        await conn.execute("SELECT set_config('app.current_profile_id', $1, false)", pid)
        # No row will match (RLS + fresh uuid); we are asserting the statement
        # is *permitted*, not that it returns data.
        await conn.fetch(
            "SELECT profile_doc FROM profiles WHERE id = $1", uuid.UUID(pid)
        )
    finally:
        await conn.close()


@pytest.mark.asyncio
async def test_worker_can_write_profile_doc_filtered_by_id(auth_headers):
    """The worker's write path: UPDATE profiles SET profile_doc = ... WHERE id = $1.

    UPDATE needs SELECT on `id` for the WHERE clause *and* UPDATE on
    `profile_doc` for the SET — the grant must cover both.
    """
    conn = await asyncpg.connect(_app_dsn())
    try:
        pid = str(uuid.uuid4())
        await conn.execute("SELECT set_config('app.current_profile_id', $1, false)", pid)
        await conn.execute(
            "UPDATE profiles SET profile_doc = $1, profile_doc_updated_at = NOW() "
            "WHERE id = $2",
            "probe", uuid.UUID(pid),
        )
    finally:
        await conn.close()


# ── The security property the column grant exists to protect ───────────────


@pytest.mark.asyncio
async def test_api_key_hash_still_denied(auth_headers):
    """The fix must not widen exposure.

    Granting SELECT on `id` must not become a table-wide grant. If this ever
    passes, someone replaced the column grant with `GRANT SELECT ON profiles`
    and handed the API role every Argon2 hash in the system.
    """
    conn = await asyncpg.connect(_app_dsn())
    try:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await conn.fetch("SELECT api_key_hash FROM profiles LIMIT 1")
    finally:
        await conn.close()


@pytest.mark.asyncio
async def test_api_key_prefix_still_denied(auth_headers):
    """Same boundary, second column — prefix is a lookup key, not public."""
    conn = await asyncpg.connect(_app_dsn())
    try:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await conn.fetch("SELECT api_key_prefix FROM profiles LIMIT 1")
    finally:
        await conn.close()


@pytest.mark.asyncio
async def test_select_star_still_denied(auth_headers):
    """`SELECT *` expands to every column, including the revoked ones."""
    conn = await asyncpg.connect(_app_dsn())
    try:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await conn.fetch("SELECT * FROM profiles LIMIT 1")
    finally:
        await conn.close()


# ── The grant itself ────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_grant_is_column_scoped_not_table_wide(auth_headers):
    """Assert the shape of the grant, not just its effect.

    A table-level SELECT would make every behavioural test above pass while
    silently exposing api_key_hash to anything that stops using `SELECT *`.
    """
    schema_dsn = os.environ.get("SAGE_SCHEMA_DSN")
    if not schema_dsn:
        pytest.skip("requires SAGE_SCHEMA_DSN")
    conn = await asyncpg.connect(schema_dsn)
    try:
        table_level = await conn.fetch(
            "SELECT privilege_type FROM information_schema.table_privileges "
            "WHERE grantee = 'sage_app' AND table_name = 'profiles' "
            "AND privilege_type = 'SELECT'"
        )
        assert table_level == [], "sage_app must not hold table-wide SELECT on profiles"

        columns = await conn.fetch(
            "SELECT column_name FROM information_schema.column_privileges "
            "WHERE grantee = 'sage_app' AND table_name = 'profiles' "
            "AND privilege_type = 'SELECT' ORDER BY column_name"
        )
        granted = {r["column_name"] for r in columns}
        assert granted == {"id", "profile_doc", "profile_doc_updated_at"}, granted
    finally:
        await conn.close()
