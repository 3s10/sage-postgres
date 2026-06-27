# SAGE v2.0 Batch 1 Fix Plan — REVISED v2
## Council-Approved After Adversarial Review Round 6

**Date:** 2026-06-27
**Status:** REVISED — Council-Approved for Implementation
**Scope:** Fixes C1, C2, C3, H1, H2, H4, H7 + dimensionality validation + SQL injection audit

---

## Council Ruling on Original Plan

The LLM Council (kimi-k2.7-code Chairman, GLM 5.2, Qwen3 coder 480b) ruled the original plan **"dangerously half-baked."**

Key council overrides:
1. **`_to_pgvector()` is rejected.** Use official `pgvector[asyncpg]` codec. The "no new dependencies" constraint is overridden for a 10KB official binding that prevents serialization bugs.
2. **Pydantic v2 APIs required.** `conlist` and `@validator` are deprecated. Use `Annotated[list[float], Field(...)]` + `@field_validator`.
3. **Migration: batched checkpointing, not one giant transaction.** Per-batch transactions + `migration_state` table for resume. Advisory lock uses hash of migration name, not `42`.
4. **Test isolation: dedicated test DB or unique profile + janitor.** `finally:` cleanup alone is not robust against SIGKILL/OOM.
5. **H2 upsert: guarded update.** Use `IS DISTINCT FROM` to avoid write amplification.
6. **Pool lifespan: FastAPI `lifespan` context manager.** Global pool without proper startup/shutdown leaks connections.
7. **Dimension as config.** `EMBEDDING_DIM = 384` drives schema, Pydantic, and migrations from one source.
8. **Profile ID: regex whitelist.** `^[a-zA-Z0-9_-]+$` prevents injection into logs and dynamic identifiers.
9. **Estimate: 1–2 days, not 3 hours.** Integration testing for database code cannot be rushed.

---

## The Problems (Council-Approved Priority)

| ID | Problem | Fix Strategy |
|:---|:---|:---|
| **C1** | `***` instead of `str` in `Annotated` | Search/replace all endpoint signatures |
| **C2/C3** | `str(embedding)` produces `[...]` not `{...}` | Use `pgvector[asyncpg]` codec, bind `list[float]` natively |
| **H1** | No NaN/Inf validation | Pydantic `@field_validator` with `math.isfinite()` |
| **H2** | Stale embeddings on upsert | `DO UPDATE SET ... WHERE ... IS DISTINCT FROM EXCLUDED` |
| **H4** | Migration not transactional/resumable | Batched transactions + `migration_state` checkpoint table + advisory lock |
| **H7** | Test data pollutes production DB | Unique timestamped profile IDs + janitor cleanup job; separate test DB preferred |
| **New** | Dimension mismatch | `EMBEDDING_DIM` config constant drives Pydantic, schema, migrations |
| **New** | SQL injection audit | Parameterized queries only; dynamic identifiers from strict whitelist |

---

## Implementation Order (Council-Approved)

### Step 1: Add `pgvector` Dependency + Register Codec

**Rationale:** The only correct way to bind vectors. Prevents all serialization bugs.

```bash
# requirements.txt
pgvector[asyncpg]>=0.2.5
```

```python
from pgvector.asyncpg import register_vector

async def _init_pool(dsn: str) -> asyncpg.Pool:
    return await asyncpg.create_pool(
        dsn=dsn,
        min_size=1,
        max_size=20,
        command_timeout=30,
        init=register_vector,  # registers vector type binding
    )
```

**After this:** All `str(embedding)` calls removed. Vectors bound as native Python lists.

### Step 2: Pydantic v2 Models + Dimension Config

```python
from __future__ import annotations
import math
from typing import Annotated
from pydantic import BaseModel, Field, field_validator

EMBEDDING_DIM = 384

class SearchRequest(BaseModel):
    profile_id: Annotated[str, Field(..., max_length=64, pattern=r'^[a-zA-Z0-9_-]+$')]
    query: Annotated[str | None, Field(default=None, max_length=4096)]
    embedding: Annotated[list[float] | None, Field(default=None, min_length=EMBEDDING_DIM, max_length=EMBEDDING_DIM)]
    top_k: Annotated[int, Field(default=5, ge=1, le=50)]
    filters: dict | None = None

    @field_validator('embedding')
    @classmethod
    def _embedding_finite(cls, v: list[float] | None) -> list[float] | None:
        if v is not None and not all(math.isfinite(x) for x in v):
            raise ValueError('embedding must not contain NaN or Inf')
        return v
```

**Impact:** C2/C3/H1/New-dimension fixed by construction. NaN/Inf → `422 Unprocessable Entity`. Wrong dimension → `422`. Invalid profile_id → `422`.

### Step 3: Fix C1 — Corrupted Type Annotation

Search/replace all endpoint signatures:
```python
# Before (broken)
authorization: *** | None, Header()] = None,

# After (fixed)
authorization: Annotated[str | None, Header()] = None,
```

### Step 4: Fix H2 — Guarded Upsert

```sql
INSERT INTO fact_embeddings_384 (fact_id, profile_id, embedding, model_version)
VALUES ($1, $2, $3, $4)
ON CONFLICT (fact_id, profile_id) DO UPDATE SET
    embedding = EXCLUDED.embedding,
    model_version = EXCLUDED.model_version,
    updated_at = NOW()
WHERE fact_embeddings_384.embedding IS DISTINCT FROM EXCLUDED.embedding
   OR fact_embeddings_384.model_version IS DISTINCT FROM EXCLUDED.model_version;
```

**Impact:** No write amplification when embedding unchanged. Updates only when data actually differs.

### Step 5: Fix H4 — Batched Checkpoint Migration

**Architecture:**
1. Acquire advisory lock: `SELECT pg_advisory_lock(hashtext('sage_v2_migration'))`
2. Check `migration_state` table — skip already-completed stores
3. For each store: batch insert in transactions, checkpoint after each batch
4. On crash: resume from last checkpoint

```python
MIGRATION_VERSION = '2026-06-27_v1'

async def migrate_with_checkpoints(conn, store_name, batch_size=500):
    # Check if already done
    state = await conn.fetchval(
        "SELECT last_id FROM migration_state WHERE store = $1 AND version = $2",
        store_name, MIGRATION_VERSION
    )
    resume_from = state or 0

    while True:
        batch = await fetch_sqlite_batch(resume_from, batch_size)
        if not batch:
            break

        async with conn.transaction():
            await conn.executemany(
                "INSERT INTO ... ON CONFLICT ...",
                batch
            )
            await conn.execute(
                """INSERT INTO migration_state (store, version, last_id)
                    VALUES ($1, $2, $3)
                    ON CONFLICT (store, version) DO UPDATE SET last_id = $3""",
                store_name, MIGRATION_VERSION, batch[-1].id
            )

        resume_from = batch[-1].id
```

### Step 6: Fix H7 — Test Isolation

**Primary:** Use separate test database DSN for gates.
**Fallback:** Unique profile ID with janitor cleanup.

```python
# Gate 07: use unique profile, cleanup in finally + janitor
import uuid, time

TEST_PROFILE = f"test_hnsw_perf_{int(time.time())}_{uuid.uuid4().hex[:8]}"

try:
    # ... run test ...
finally:
    # Best effort cleanup
    try:
        await conn.execute("DELETE FROM facts WHERE profile_id = $1", TEST_PROFILE)
        await conn.execute("DELETE FROM fact_embeddings_384 WHERE profile_id = $1", TEST_PROFILE)
    except Exception:
        pass  # logged but not fatal
```

**Add janitor cron:** Reap orphaned `test_*` profiles older than 24 hours.

### Step 7: Pool Lifespan Management

```python
from contextlib import asynccontextmanager
from fastapi import FastAPI

@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.pool = await _init_pool(SAGE_DSN)
    yield
    await app.state.pool.close()

app = FastAPI(lifespan=lifespan)

# In endpoints: use app.state.pool
pool = request.app.state.pool
```

**Impact:** Pool created on startup, closed cleanly on shutdown. No leaked connections.

### Step 8: SQL Injection Audit

Checklist:
- [ ] All SQL uses `$1, $2` parameters
- [ ] No f-strings in SQL queries
- [ ] Dynamic identifiers (table names) from strict whitelist only
- [ ] Profile ID validated by Pydantic regex before any query

---

## Files to Modify

| File | Changes |
|:---|:---|
| `requirements.txt` | Add `pgvector[asyncpg]>=0.2.5` |
| `sage_mcp_server.py` | C1, C2, H1, H2, Pydantic models, dimension config, pool lifespan, profile regex |
| `sage_migrate.py` | C3, H4, H5, checkpoint migration, advisory lock hash, dimension config |
| `tests/gate_07_hnsw_perf.py` | H7, unique profile, cleanup, janitor |
| `schema/` | Add `migration_state` table DDL |

---

## Success Criteria

1. `python -c "import sage_mcp_server"` — clean import
2. Pydantic model rejects NaN embedding → `422`
3. Insert fact with embedding → retrieve by nearest neighbor → same fact returned
4. Update fact text → new embedding stored (not stale)
5. Migration dry-run → checksums match; crash → resumes from checkpoint
6. Gate 07 runs → 0 rows left in production DB
7. Pool closes cleanly on SIGTERM
8. All SQL parameterized; no f-string injection surface

---

## Estimated Effort (Council-Approved)

| Task | Time |
|:---|:---|
| pgvector codec + dependency | 1 h |
| Pydantic v2 models + validators | 2–3 h |
| C1 fix | 5 min |
| H2 guarded upsert + tests | 1–2 h |
| H4 checkpointed migration | 3–5 h |
| H7 test isolation + janitor | 2–3 h |
| Pool lifespan + graceful shutdown | 1 h |
| SQL injection audit | 1–2 h |
| Integration testing | 3–5 h |
| **Total** | **1–2 days** |

---

## Rejected Approaches (Council Overrides)

| Approach | Reason for Rejection |
|:---|:---|
| `_to_pgvector()` helper | Fragile float formatting, loses type boundary, slower than binary binding |
| One giant transaction for migration | MVCC bloat, blocks autovacuum, WAL inflation |
| `finally:` cleanup for test data | Fails on SIGKILL, OOM, segfault, dead connection |
| `conlist` and `@validator` (Pydantic v1) | Deprecated in Pydantic v2; use `Annotated` + `@field_validator` |
| 3-hour estimate | Planning fallacy; database integration testing requires real time |
