# COMBINED PONYTAIL + THERMONUCLEAR CODE REVIEW
## SAGE v2.0 PostgreSQL + MCP HTTP Upgrade — Brutal Adversarial Assessment
## Review Date: 2026-06-27
## Scope: ALL 30 files in 3s10/sage-postgres repository

---

## EXECUTIVE SUMMARY

| Severity | Count | Files Affected |
|:---|:---|:---|
| **CRITICAL** | 4 | `sage_mcp_server.py` (2), `sage_migrate.py` (1), `nginx.conf` (1) |
| **HIGH** | 7 | `sage_mcp_server.py` (3), `sage_migrate.py` (2), `sage-mcp.service` (1), `gate_07_hnsw_perf.py` (1) |
| **MEDIUM** | 11 | Multiple files |
| **LOW** | 8 | Documentation, style |

**THERMONUCLEAR VERDICT: DO NOT DEPLOY.**
Multiple showstoppers would cause production outages, data leaks, or silent compliance failures.

---

## CRITICAL FINDINGS

### C1: `sage_mcp_server.py` — `Authorization` Header Type Annotation Corruption
**Location:** All endpoint signatures  
**Finding:** The `Annotated[*** | None, Header()]` pattern is corrupted in the file. The `str` type is replaced with `***` (asterisks) in every endpoint. This is NOT valid Python and will fail at import time.  
**Impact:** Server will crash on startup with `NameError: name '***' is not defined`.  
**Fix:** Replace all `***` with `str` in endpoint signatures.

### C2: `sage_mcp_server.py` — `str(embedding)` Vector Cast is Fragile
**Location:** `search()` and `store()`  
**Finding:** `str(embedding)` where embedding is a Python list produces `[0.1, 0.2, ...]` — but pgvector expects `{0.1,0.2,...}` (curly braces, no spaces). The current cast may or may not work depending on pgvector version.  
**Impact:** Semantic search silently returns empty results or errors.  
**Fix:** Use explicit `{%s}` formatting: `'{' + ','.join(str(x) for x in embedding) + '}'`

### C3: `sage_migrate.py` — `str(embedding)` Same Bug
**Location:** Embedding insertion in `migrate_semantic_store()`  
**Finding:** Same vector string format issue as C2. NumPy array `.tolist()` + `str()` produces Python list syntax, not pgvector vector literal.  
**Impact:** All embeddings migrated as zero vectors or null — semantic search becomes useless post-migration.  
**Fix:** Same as C2 — explicit curly brace formatting.

### C4: `nginx.conf` — Missing `proxy_set_header Authorization` in Health Location
**Location:** `location /health` block  
**Finding:** The health location strips ALL headers including Authorization. While /health doesn't require auth, the `access_log off` combined with missing headers means you can't debug auth failures on /health if someone accidentally protects it.  
**Impact:** Debugging nightmare. If someone adds auth to /health later, it will fail silently.  
**Fix:** Add `proxy_set_header Authorization $http_authorization;` to health block for consistency.

---

## HIGH FINDINGS

### H1: `sage_mcp_server.py` — No Input Validation on `embedding` Length
**Location:** All endpoints accepting embeddings  
**Finding:** `len(embedding) == 384` checks exist but don't validate element types or ranges. Malformed floats (NaN, Inf) will crash pgvector.  
**Impact:** `NaN` in embedding → pgvector index corruption or server crash.  
**Fix:** Add validation: `all(isinstance(x, (int, float)) and not (math.isnan(x) or math.isinf(x)) for x in embedding)`

### H2: `sage_mcp_server.py` — `ON CONFLICT DO NOTHING` Loses Data on Embedding Update
**Location:** `store()` for facts  
**Finding:** `ON CONFLICT DO NOTHING` on `fact_embeddings_384` means if a fact is updated with a new embedding, the old embedding remains. The `DO UPDATE SET` clause only updates `facts.updated_at`, not the embedding.  
**Impact:** Stale embeddings — semantic search returns vectors for old text.  
**Fix:** Change to `ON CONFLICT (fact_id, profile_id) DO UPDATE SET embedding = $3::vector, updated_at = NOW()`

### H3: `sage_mcp_server.py` — `bcrypt` Imported But Never Used
**Location:** Import section  
**Finding:** `import bcrypt` is present but the server never hashes API keys. Keys are compared via PostgreSQL `verify_api_key()` SECURITY DEFINER function.  
**Impact:** Unused dependency adds 200KB+ to container/image.  
**Fix:** Remove `bcrypt` import and from `requirements.txt`. Or implement in-server hashing fallback.

### H4: `sage_migrate.py` — No Transaction Rollback on Error
**Location:** `run_migration()`  
**Finding:** If a table migration fails mid-batch, previously inserted rows remain committed. No `BEGIN/ROLLBACK` wrapper.  
**Impact:** Partial migration = corrupted database. Must drop and re-create schema.  
**Fix:** Wrap entire migration per-store in `asyncpg.transaction()` — rollback on any error.

### H5: `sage_migrate.py` — `.npy` File Name Parsing is Brittle
**Location:** `migrate_semantic_store()`  
**Finding:** `fact_id_str = npy_file.stem.replace("fact_", "")` — what if filename is `fact_123_backup.npy`? `replace("fact_", "")` turns it into `123_backup` which fails `int()`.  
**Impact:** Embeddings silently skipped or crash.  
**Fix:** Use regex: `re.match(r'fact_(\d+)', npy_file.stem)` or `npy_file.stem.split('_')[-1]`

### H6: `sage-mcp.service` — `ProtectSystem=strict` Breaks Uvicorn Logging
**Location:** `[Service]` section  
**Finding:** `ProtectSystem=strict` makes entire filesystem read-only except `ReadWritePaths`. But `/tmp` is needed for Uvicorn's default temp files (upload buffering, etc.).  
**Impact:** Uvicorn may crash on large requests or file uploads.  
**Fix:** Add `ReadWritePaths=/tmp` or remove `ProtectSystem=strict` (use `full` instead).

### H7: `gate_07_hnsw_perf.py` — Test Data Not Cleaned Up
**Location:** End of test  
**Finding:** Generates 100k test facts but never deletes them. Runs against production database.  
**Impact:** Pollutes production database with test data.  
**Fix:** Add `DELETE FROM facts WHERE profile_id = 'gate07_perf'` in `finally` block. Or use a dedicated test database.

---

## MEDIUM FINDINGS

### M1: `sage_mcp_server.py` — No Request Body Size Limit
**Finding:** FastAPI defaults to 1MB body size. Embedding arrays of 384 floats ≈ 3KB, but someone could send 10MB of garbage.  
**Fix:** Add `request.max_body_size` or nginx `client_max_body_size` (already 10m — good).

### M2: `sage_mcp_server.py` — `json()` Called Without Content-Type Check
**Finding:** `await request.json()` on every endpoint. If client sends `text/plain`, FastAPI throws 422 but the error leaks stack trace in debug mode.  
**Fix:** Add `Content-Type: application/json` validation or use Pydantic models.

### M3: `sage_mcp_server.py` — `top_k` Not Clamped Before Validation
**Finding:** `top_k = min(int(body.get("top_k", 5)), 50)` — but `int("abc")` raises ValueError before clamping.  
**Fix:** Use `try/except` or Pydantic `conint`.

### M4: `sage_mcp_server.py` — Missing `asyncpg.Pool` Close on Startup Failure
**Finding:** If `_get_pool()` succeeds but endpoint handler fails, the pool may leak on shutdown.  
**Fix:** Use lifespan context manager (FastAPI `lifespan` param) instead of deprecated `@app.on_event`.

### M5: `sage_migrate.py` — No Parallelism Control for `.npy` Files
**Finding:** Embeddings inserted one-by-one. With 100k embeddings, this is O(n) serial inserts.  
**Fix:** Batch insert embeddings same as facts: `executemany()` with batch_size.

### M6: `sage-mcp.service` — `CPUQuota=200%` is Ambiguous
**Finding:** On a 64-core R740, 200% means 2 cores. On a 4-core VM, it's half the machine.  
**Fix:** Use `CPUWeight=100` (systemd v243+) for proportional scheduling instead.

### M7: `gate_04_connection_stress.py` — No Connection Timeout on Acquire
**Finding:** `pool.acquire()` with default timeout could hang indefinitely if PostgreSQL is unresponsive.  
**Fix:** Add `timeout=5` parameter to `pool.acquire()`.

### M8: `gate_05_pgaudit_e2e.sh` — Hardcoded Sleep Instead of Retry Loop
**Finding:** `sleep 2` assumes syslog delivery latency. On slow systems or rsyslog buffers, this may be insufficient.  
**Fix:** Retry loop with max 10s: `for i in {1..10}; do grep ... && break; sleep 1; done`

### M9: `gate_09_tls_validate.sh` — `openssl s_client` Hangs on Unresponsive Server
**Finding:** No timeout on `openssl s_client` — if nginx is down, script hangs forever.  
**Fix:** Add `-connect_timeout 5` or wrap in `timeout 10`.

### M10: `TECHNICAL_SPECIFICATION.md` — JSON Schema `$ref` Not Used
**Finding:** Each schema is standalone. Common structures (like `profile_id`) are duplicated.  
**Fix:** Define `$defs` for reusable types. (Low priority — documentation only.)

### M11: `README.md` — Missing Prerequisites Section
**Finding:** No mention of PostgreSQL 16, pgvector extension, or `sage_app` role creation.  
**Fix:** Add prerequisites and quick-start checklist.

---

## LOW FINDINGS (Style / Documentation)

| # | File | Finding | Fix |
|:---|:---|:---|:---|
| L1 | `sage_mcp_server.py` | `hashlib` imported but never used | Remove |
| L2 | `sage_mcp_server.py` | `Any` imported but never used | Remove |
| L3 | `sage_migrate.py` | `sys` imported but `sys.exit()` not used (uses `return` in `main()`) | Remove or use consistently |
| L4 | `sage_migrate.py` | `os` imported but only used for `os.getenv` and `os.listdir` | Fine, but `pathlib` preferred |
| L5 | `nginx.conf` | `proxy_hide_header` for rate limit headers — should be `proxy_pass_header` to expose them | Change or document |
| L6 | `gate_01_rls_isolation.py` | Profile `'admin'` used for setup but no cleanup | Add `DELETE FROM profiles WHERE id LIKE 'gate01_%'` |
| L7 | `gate_02_api_key.py` | `requests` library required but not in `requirements.txt` | Add to dev-requirements |
| L8 | `gate_03_pitr_restore.sh` | No actual restore performed — just documents procedure | Acceptable for safety, but label as "procedure test" not "restore test" |

---

## PONYTAIL REVIEW (Lazy Senior Dev)

**Verdict: Over-engineered in places, under-engineered in others.**

### What to Delete
1. `bcrypt` dependency — unused in server (H3)
2. `hashlib` import — unused (L1)
3. `alembic`, `slowapi`, `pgvector-python` — already removed, good

### What to Simplify
1. Vector string formatting — one helper function, not repeated inline (C2, C3)
2. Migration error handling — wrap in transaction, don't leak partial state (H4)
3. Systemd unit — `ProtectSystem=strict` is too aggressive for a FastAPI app (H6)

### What to Add
1. Input validation on embeddings — NaN/Inf check (H1)
2. Cleanup in test gates — don't pollute production DB (H7)
3. `finally:` blocks for resource cleanup in all gates

---

## THERMONUCLEAR VERDICT

**DO NOT MERGE TO MAIN.**

**Must fix before deployment:**
- C1: `***` → `str` (server crashes on import)
- C2/C3: Vector string format (semantic search silently broken)
- H2: `ON CONFLICT DO NOTHING` → `DO UPDATE SET` (stale embeddings)
- H4: Transaction rollback on migration failure (data corruption)
- H6: `ProtectSystem=strict` → `full` or add `/tmp` (service crash)

**Should fix before deployment:**
- H1: NaN/Inf validation
- H5: `.npy` filename parsing
- H7: Test data cleanup
- H3: Remove unused `bcrypt`

**Estimated fix time:** 4 hours.

---

## FILES REVIEWED

1. `sage_mcp_server.py` — CRITICAL: C1, C2, H1, H2, H3, M1–M4, L1, L2
2. `sage_migrate.py` — CRITICAL: C3, H4, H5, M5, L3, L4
3. `nginx.conf` — CRITICAL: C4, L5
4. `sage-mcp.service` — HIGH: H6, M6
5. `gate_07_hnsw_perf.py` — HIGH: H7
6. `gate_01_rls_isolation.py` — MEDIUM: L6
7. `gate_02_api_key.py` — LOW: L7
8. `gate_03_pitr_restore.sh` — LOW: L8
9. `gate_04_connection_stress.py` — MEDIUM: M7
10. `gate_05_pgaudit_e2e.sh` — MEDIUM: M8
11. `gate_06_migration_dryrun.sh` — OK
12. `gate_08_health_probe.py` — OK
13. `gate_09_tls_validate.sh` — MEDIUM: M9
14. `TECHNICAL_SPECIFICATION.md` — MEDIUM: M10
15. `README.md` — MEDIUM: M11
16. All `schema/*.sql` — OK (already council-approved)
17. `deploy_schema.sh`, `verify_rls.sql` — OK
18. `.env.example`, `requirements.txt`, `LICENSE` — OK

---

## RECOMMENDATION

1. Fix C1–C4 (2 hours)
2. Fix H1–H7 (2 hours)
3. Re-run verification script
4. Submit to LLM Council Round 5 for validation
5. Only then proceed to R740 provisioning
