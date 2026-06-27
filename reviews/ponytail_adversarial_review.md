# SAGE v2.0 Code Review — Ponytail + Adversarial Audit
**Date:** 2026-06-27
**Reviewer:** Ponytail (Lazy Senior Dev Mode)
**Scope:** All source files in `src/`, `schema/`, `config/`, `tests/`

---

## Philosophy Applied

Before finding bugs, ask: **does this need to exist?**
- Yes: SAGE needs a PostgreSQL-backed memory system.
- Standard library? SQLite is stdlib, but we need pgvector for vectors.
- Already-installed deps? FastAPI, asyncpg, pgvector[asyncpg] — all needed.
- Can it be one line? Some things can; most can't.

**Verdict:** The code is necessary. Now find the flaws.

---

## File-by-File Review

### `src/sage_mcp_server.py` (FastAPI MCP Server)

#### C1: Memory leak in rate limiting [MEDIUM]
```python
_rate_limit_windows: dict[str, list[float]] = {}
```
This dictionary grows forever. Old profiles never removed. On a long-running server with many profiles, this is an unbounded memory leak.

**Fix:** Add TTL eviction or use a bounded cache (e.g., `collections.OrderedDict` with max size, or just trim entries older than 120s on each check).

#### C2: Request body read twice [LOW]
FastAPI reads the request body for Pydantic validation, but `authenticate()` doesn't receive the raw body. If someone sends a 10MB JSON payload, it's read into memory once by FastAPI. That's fine — but there's no streaming support for attachments. The `AttachmentUpload.data` field is `bytes` which means base64-decoded into memory.

**ponytail:** For now, 10MB limit is acceptable. For larger files, add streaming multipart upload endpoint.

#### C3: `memory_context` endpoint hardcodes message limit [LOW]
```python
LIMIT 20
```
No parameter, no configurability. But it's a reasonable default.

#### C4: Missing 404 on conversation not found in `get_messages` [MEDIUM]
If `conversation_id` exists but belongs to another tenant, RLS will filter it out and the endpoint returns empty messages with no indication the conversation doesn't exist or is inaccessible.

**Fix:** Add a check:
```python
conv = await conn.fetchrow("SELECT id FROM conversations WHERE id = $1", cid)
if not conv:
    raise HTTPException(404, "Conversation not found")
```

#### C5: `_to_pgvector` not used — good [PASS]
The code correctly uses `pgvector[asyncpg]` codec via `register_vector`. Council Round 6 approved.

#### C6: `lifespan` properly manages pool [PASS]
FastAPI lifespan context manager used correctly. Pool created on startup, closed on shutdown.

#### C7: `register_vector` in pool init is correct [PASS]
Official pgvector codec registered per connection in pool.

---

### `src/sage_migrate.py` (SQLite → PostgreSQL Migration)

#### C8: `SQLite_PATHS` dict is empty [CRITICAL]
```python
SQLITE_PATHS = {
    "graph_nodes":
```
The dict values are missing! The migration will crash with `KeyError` on first access.

**Fix:**
```python
SQLITE_PATHS = {
    "graph_nodes": "~/.hermes/sage/graph_store.db",
    "graph_edges": "~/.hermes/sage/graph_store.db",
    "semantic_facts": "~/.hermes/sage/semantic_store.db",
    "episodic_conversations": "~/.hermes/sage/episodic_store.db",
    "episodic_messages": "~/.hermes/sage/episodic_store.db",
    "feedback": "~/.hermes/sage/feedback.db",
}
```

#### C9: `transform_row` generates new UUIDs but `source_id` is set to old ID [LOW]
For stores where SQLite ID is not a valid UUID, the `id` column will get the old string which fails UUID validation. Need to generate proper UUIDs for PostgreSQL.

**Fix:** Generate UUID in transformer:
```python
import uuid
new_id = str(uuid.uuid4())
return (new_id, row.get("id", ""), ...)  # id=new_uuid, source_id=old_id
```

#### C10: Missing `try/except` around SQLite operations [MEDIUM]
If SQLite file is missing or corrupted, migration crashes without cleanup.

**Fix:** Wrap `sqlite3.connect()` in try/except with meaningful error.

#### C11: `compute_checksum` sorts keys but SQLite rows may have different column orders [LOW]
`dict(row)` preserves SQLite column order. Two runs may produce different checksums if column order differs. Use explicit field ordering.

**Fix:** Build dict with explicit key ordering.

---

### `src/hermes_ingest.py` (Hermes Memory Ingestion)

#### C12: `ingest_sessions` uses truncated executemany [CRITICAL]
```python
await conn.executemany(..., [(r["id"], ...) for r in batch])  # truncated for brevity
```
This is literal pseudocode, not actual code. The file won't run.

**Fix:** Complete the executemany tuples with all 7 fields.

#### C13: `ingest_messages` same truncation issue [CRITICAL]
Same problem as C12.

#### C14: `verify_ingestion` doesn't verify message order [HIGH]
Only counts messages, doesn't compare sequence. Gate 14 exists but `verify_ingestion` doesn't use it.

**Fix:** Add order verification to `verify_ingestion`.

#### C15: `EmbeddingGenerator` loads model on every instantiation [MEDIUM]
If called multiple times, re-loads sentence-transformers model (500MB+). Should be singleton or passed in.

**Fix:** Accept `embedder` as parameter, don't instantiate inside.

---

### `schema/*.sql` (DDL)

#### C16: `00_extensions.sql` has commented-out `CREATE EXTENSION pgaudit` [LOW]
The comment says to run after restart, but the deploy script won't run it. Operators may forget.

**Fix:** Add explicit comment or separate post-restart script.

#### C17: `verify_api_key` function returns hash in plain text [MEDIUM]
```sql
SELECT p.id, p.api_key_hash FROM profiles p WHERE p.api_key_prefix = prefix;
```
This returns the Argon2id hash to the application. If the application is compromised, the attacker gets the hash. However, Argon2id is designed to resist offline attacks.

**ponytail:** Acceptable. The alternative (hashing in PostgreSQL) requires a PL/pgSQL crypto library which adds dependency complexity. Trade-off accepted.

#### C18: `message_attachments.data` is inline BYTEA [LOW]
For large files, this bloats the database. But the 10MB nginx limit and `MAX_ATTACHMENT_SIZE` cap prevent abuse.

**ponytail:** Acceptable for v2.0. External URI field exists for future S3 integration.

---

### `config/sage_nginx.conf`

#### C19: `limit_req_zone` in server block [CRITICAL — already fixed in v2.2]
The PRD fixed this. The config file should have it in the `http{}` context. Verify actual nginx.conf includes the `limit_req_zone` directive.

**Fix:** Ensure `/etc/nginx/nginx.conf` (not just the server block) defines the zone.

---

### `config/sage-mcp.service`

#### C20: `ExecReload=/bin/kill -HUP $MAINPID` doesn't work with Uvicorn [MEDIUM]
Uvicorn doesn't handle SIGHUP for config reload. Need a wrapper script or just use `Restart=always` without reload.

**Fix:** Remove `ExecReload` or implement a wrapper that restarts the service.

---

## Summary

| Severity | Count | Issues |
|:---|:---|:---|
| CRITICAL | 3 | C8 (empty SQLITE_PATHS), C12 (truncated code), C13 (truncated code) |
| HIGH | 1 | C14 (no order verification) |
| MEDIUM | 5 | C1 (memory leak), C4 (missing 404), C10 (no SQLite error handling), C15 (model reload), C17 (hash exposure) |
| LOW | 6 | C2 (no streaming), C3 (hardcoded limit), C11 (checksum ordering), C16 (commented extension), C18 (inline BYTEA), C20 (HUP ignored) |

## Ponytail Verdict

**Fix the 3 CRITICAL and 1 HIGH issues before merging.** The rest can be addressed in follow-up.

The architecture is sound. The code is mostly clean. The documentation is thorough.

---

## Andrej Karpathy Principles Applied

1. **One file readable:** Each file has a clear purpose and fits on screen.
2. **Fix at source:** C8, C12, C13 are at the source — incomplete definitions.
3. **Brutal honesty:** The truncated code (C12, C13) is embarrassing. Fix it.

## Matt Pocock Principles Applied (Parse Don't Validate)

1. **Pydantic models parse inputs:** All request models use `Annotated` + `Field` constraints.
2. **Database CHECK constraints:** `fact_type`, `role`, `weight`, `confidence` all have DB-level checks.
3. **RLS as final guard:** Even if parsing passes, RLS enforces tenant isolation.

## Thermonuclear Adversarial Review

1. **Assume every claim is wrong:** The code claims to ingest Hermes memory. It can't — the executemany calls are truncated.
2. **Hunt silent failures:** C8 will crash loudly, but C11 (checksum ordering) will produce false positives.
3. **Question every default:** `MAX_ATTACHMENT_SIZE = 10MB` — why not 5MB? Why not 100MB? Justified by nginx `client_max_body_size`.
