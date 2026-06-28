# SAGE v2.0 — Full Adversarial Code & Documentation Audit (v3.0)

**Date:** 2026-06-27  
**Repo:** `3s10/sage-postgres` @ `6fc7b13`  
**Method:** jCodeMunch-indexed symbol retrieval + targeted file reads (111 symbols, 25 indexed files)  
**Personas:** Ponytail (lazy correctness), Pocock (types/invariants), Karpathy (readability), Thermonuclear (malice), Document Skeptic (docs vs reality)

---

## Executive Summary

| Severity | Count | Verdict |
|:---|:---:|:---|
| **Critical** | 8 | Ship-blocking |
| **High** | 12 | Must fix before any production claim |
| **Medium** | 11 | Fix before Council re-submission |
| **Low** | 7 | Hygiene / drift cleanup |

**Verdict: REJECT.** The README, ROADMAP, TECHNICAL_SPECIFICATION, and MIGRATION docs describe a production-ready, council-approved system. The code, schema, and tests tell a different story: migration and ingestion cannot succeed under the documented RLS model, half the validation gates are fiction, and at least one API endpoint is structurally wrong.

The v2.7 adversarial review identified schema FK and advisory-lock issues; several of those were fixed. This audit treats the *current* tree as ground truth and is intentionally harsher on documentation fraud and test theater.

---

## Critical Issues (Ship-Blocking)

### C1 — Migration cannot write through RLS (entire `sage_migrate.py` path)

**Files:** `src/sage_migrate.py`, all `schema/*.sql` RLS policies  
**Thermonuclear**

`sage_migrate.py` connects as `sage_app` (default DSN) and never calls `set_config('app.current_profile_id', ...)`. Every data table has `FORCE ROW LEVEL SECURITY` with:

```sql
WITH CHECK (profile_id = NULLIF(current_setting('app.current_profile_id', true), '')::UUID)
```

When the GUC is unset, `NULL = profile_id` → NULL → **INSERT denied**. The migration engine will fail on the first batch write. Dry-run skips writes and will **false-pass**.

Additionally, `migration_state` revokes all privileges from `sage_app` except SELECT (`schema/06_migration_state.sql`), but `migrate_store()` INSERT/UPDATEs checkpoints as the same role → **permission denied** even if RLS were bypassed.

**Fix:** Dedicated migration role (`sage_migrator`) with documented escape hatch, or set tenant GUC inside an explicit transaction per batch; grant migration_state writes to migrator only.

---

### C2 — Semantic migration drops all embeddings

**Files:** `src/sage_migrate.py`, `docs/MIGRATION.md`  
**Thermonuclear**

`sage_migrate.py` migrates `semantic_facts` into `facts` but never touches `fact_embeddings_384`. Zero references to `embedding`, `.npy`, or `fact_embeddings` in the script.

`docs/MIGRATION.md` claims `.npy` import from `embeddings/` and per-row checksum verification. **None of this exists in code.** After migration, semantic search returns nothing useful.

**Fix:** Implement `.npy`/SQLite embedding import with batch upsert into `fact_embeddings_384`, or delete the claim from all docs until implemented.

---

### C3 — `hermes_ingest.py` crashes on every session row

**File:** `src/hermes_ingest.py` (`ingest_sessions`, `ingest_messages`)  
**Pocock**

Code uses `row.get("title")` on `sqlite3.Row` objects. **`sqlite3.Row` has no `.get()` method** — confirmed at runtime (`AttributeError`). Ingestion dies on the first session.

**Fix:** `row["title"] if "title" in row.keys() else None` or `dict(row)`.

---

### C4 — Attachment upload inserts wrong FK (conversation ID as message ID)

**File:** `src/sage_mcp_server.py` → `upload_attachment()`  
**Thermonuclear**

```python
INSERT INTO message_attachments (..., message_id, ...)
VALUES (..., cid, ...)  # cid = conversation_id
```

`message_attachments.message_id` FK references `messages(id)`, not `conversations(id)`. Endpoint path has no `message_id` parameter. Attachments are **unusable** — FK violation or orphan garbage if constraints differ.

**Fix:** Change route to `/conversations/{id}/messages/{message_id}/attachments` or require `message_id` in body.

---

### C5 — Validation gates are theater (wrong schema, wrong GUC, missing files)

**Files:** `tests/*`, `docs/TECHNICAL_SPECIFICATION.md`  
**Document Skeptic**

| Claim | Reality |
|:---|:---|
| 15 gates, `run_all_gates.py` | **10 gate files exist.** No `run_all_gates.py`. Gates 11–15 are **missing**. |
| Gate numbering | **Two different "Gate 01"** files (`gate_01_schema_verify.py`, `gate_01_rls_isolation.py`). |
| RLS test GUC | Tests use `SET LOCAL app.current_profile` — schema uses **`app.current_profile_id`**. Tests exercise a nonexistent setting. |
| Profile IDs | Gates use strings `'gate01_a'` — schema requires **UUID** `profile_id` + mandatory `fact_type`, `text_hash`, etc. |
| Gate 07 upsert | `ON CONFLICT (text, profile_id)` — actual unique constraint is **`(profile_id, text_hash)`**. |
| Gate 06 CLI | Shell passes `--sage-dir` — **`sage_migrate.py` has no such argument**. |
| Gate 02 | Sends `"query"` without `"embedding"` — server returns **400**, test treats non-401 as acceptable. |
| DSN defaults | Gates use `sage_memory` DB; README/schema use **`sage`**. |

**Fix:** Delete or quarantine broken gates; rebuild gate suite against actual schema; add `tests/run_all_gates.py` only when gates exist.

---

### C6 — `docs/MIGRATION.md` describes a different program

**File:** `docs/MIGRATION.md`  
**Document Skeptic**

Documented CLI flags (`--sage-dir`, `--dsn`), single-pass semantics, per-row checksum output (`CHECKSUM: ALL MATCH`), and `.npy` embedding import **do not match** `sage_migrate.py` (which has `--dry-run`, `--profile` only, resumable checkpoints, batch checksums to `migration_state`).

This is not drift — it's **false documentation** that will cause botched cutovers.

**Fix:** Rewrite MIGRATION.md from the actual argparse surface and behavior, or implement the documented interface.

---

### C7 — Migration upsert references nonexistent column

**File:** `src/sage_migrate.py` → `episodic_conversations` upsert  
**Pocock**

SQL includes `updated_at = NOW()` on `conversations`, but `schema/04_episodic.sql` defines **no `updated_at` column** on `conversations`.

**Fix:** Add column to schema or remove from upsert.

---

### C8 — `--profile default` is not a UUID

**File:** `src/sage_migrate.py`  
**Pocock**

Default profile `"default"` is passed directly as `profile_id` UUID column value. PostgreSQL will reject unless `default` is castable to UUID (it is not).

**Fix:** Resolve profile by name via lookup, or require explicit UUID.

---

## High Issues

### H1 — In-memory rate limiter is not thread-safe (comment lies)

**File:** `src/sage_mcp_server.py` → `check_rate_limit()`

Comment says *"global lock means no race condition"* but **there is no lock**. With `SAGE_WORKERS > 1` or async concurrency, limits are bypassed. nginx rate limit in `config/sage_nginx.conf` is per-IP, not per-profile as docs imply.

---

### H2 — Request tracing corrupts global logging

**File:** `src/sage_mcp_server.py` → `request_tracing` middleware

Calls `logging.setLogRecordFactory()` per request, never restores previous factory. Under concurrent load, log `request_id` attribution races across requests.

---

### H3 — `memory/search` advertises `query` but requires `embedding`

**File:** `src/sage_mcp_server.py`, `docs/TECHNICAL_SPECIFICATION.md`

`SearchRequest.query` is optional; handler **always 400s without embedding**. Docs/README imply semantic search; server is embedding-only passthrough. Misleading API contract.

---

### H4 — `similarity` field returns distance, not similarity

**File:** `src/sage_mcp_server.py`

Uses pgvector `<=>` (cosine **distance**) but JSON key is `"similarity"`. Lower values = closer, opposite of consumer expectations. Ranking docs/examples are wrong.

---

### H5 — `hermes_ingest.py` uses session-scoped GUC, not transaction-local

**File:** `src/hermes_ingest.py`

Uses `SET app.current_profile_id = $1` (session scope) instead of `set_config(..., true)`. Differs from server pattern (Council Round 13). Risk of GUC leakage on pooled connections if pool is introduced later.

---

### H6 — `hermes_ingest.py` never wraps work in transactions

**File:** `src/hermes_ingest.py`

Claims "atomic per-session transactions" in docstring. Uses bare `executemany` with autocommit — partial failure leaves inconsistent sessions/messages/facts.

---

### H7 — Store upsert can leave stale embeddings

**File:** `src/sage_mcp_server.py` → `memory_store()`

`ON CONFLICT ... DO UPDATE` guarded by text/confidence change only. Same text + new embedding → fact row unchanged, embedding upsert still runs — OK. But text change guard may skip fact update while embedding update uses old `actual_fact_id` — edge cases around conflict predicates need audit.

---

### H8 — `verify_api_key` prefix-only lookup (8-char prefix)

**Files:** `schema/01_profiles.sql`, `schema/07_roles.sql`

Prefix is 8 hex chars (~32 bits entropy). Unique constraint helps, but documentation generates `sage_` + 4 bytes = predictable prefix space. Brute-force prefix enumeration feasible before Argon2 check.

---

### H9 — Auth docs contradict implementation

**Files:** `docs/TECHNICAL_SPECIFICATION.md`, `docs/PRD-v1.3.md`

Docs mention `X-API-Key` header in one section, `Bearer` token in another. Code uses **Bearer only**. PRD references `app.current_profile`; code uses `app.current_profile_id`.

---

### H10 — `deploy_schema.sh` defaults to app role for DDL

**File:** `schema/deploy_schema.sh`

Default DSN `postgresql://sage_app@localhost/sage`. Script runs `CREATE ROLE`, `CREATE EXTENSION`, `ALTER SYSTEM` (pgaudit) — requires superuser/`sage_schema_owner`, not `sage_app`.

---

### H11 — Duplicate divergent deploy configs

**Files:** `config/sage_nginx.conf`, `deploy/nginx.conf`, `config/sage-mcp.service`, `deploy/sage-mcp.service`

Two nginx configs (one has rate limiting + undefined `$request_id`, one has upstream keepalive + Authorization forwarding). Two systemd units with different paths/users. No canonical source of truth.

---

### H12 — README claims "No pgvector-python" while importing it

**Files:** `README.md`, `ROADMAP.md`, `src/requirements-server.txt`, `src/sage_mcp_server.py`

Principle #2: *"No pgvector-python"*. Dependency `pgvector[asyncpg]>=0.2.5` and `from pgvector.asyncpg import register_vector` say otherwise.

---

## Medium Issues

### M1 — ROADMAP false status claim

**File:** `ROADMAP.md` line 12

*"What works now: Schema, server code, migration script, ingestion script, documentation — all council-approved."*

Migration and ingestion are broken (C1–C4, C7–C8). Documentation contradicts code (C6). This statement is **false**.

---

### M2 — TECHNICAL_SPEC broken markdown / truncated Indexes section

**File:** `docs/TECHNICAL_SPECIFICATION.md` ~line 323

Indexes table header exists; rows stop abruptly; `## Security Model` follows without closing table. Rendered docs are broken.

---

### M3 — `gate_01_schema_verify.py` missing FORCE RLS check

Checks `relrowsecurity` but not `relforcerowsecurity`. Policies can be bypassed by table owner if FORCE not enabled (schema does enable it — gate should verify).

---

### M4 — Graph migration UUID/id confusion

**File:** `src/sage_migrate.py` → `transform_row()` for graph nodes/edges

Uses SQLite string IDs as PostgreSQL UUIDs when present. v1 SQLite IDs may not be valid UUID strings → insert failures.

---

### M5 — Feedback migration `ON CONFLICT DO NOTHING` without target

**File:** `src/sage_migrate.py`

`ON CONFLICT DO NOTHING` without conflict target relies on primary key only. Silent skip on duplicate `id` — no update path for changed feedback rows.

---

### M6 — `memory_feedback` UUID parse crash

**File:** `src/sage_mcp_server.py`

`uuid.UUID(req.fact_id)` without try/except → 500 on malformed UUID instead of 400.

---

### M7 — No embedding model version pinning in server store path

Hardcodes `"all-MiniLM-L6-v2"` string in SQL while ingest uses `sentence-transformers/all-MiniLM-L6-v2` — inconsistent model_version values break future model migration queries.

---

### M8 — pgAudit `ALTER SYSTEM` in schema deploy

**File:** `schema/02_pgaudit.sql`

Requires superuser; mutates cluster-wide config; inappropriate for idempotent schema deploy on shared clusters.

---

### M9 — Missing `verify_schema.sql` referenced by deploy script

**File:** `schema/deploy_schema.sh`

Prints `psql $DSN -f verify_schema.sql` — **file does not exist**.

---

### M10 — PRD version schizophrenia

Files reference PRD v1.3, v2.2, v2.7 interchangeably. Tests cite "PRD v1.3 §18". No single requirements source of truth in repo.

---

### M11 — `.env.example` / secrets hygiene

Remote URL in local git config may contain embedded credentials (environment issue). `.env.example` correctly omits secrets but production key generation in README uses inline Python without transaction safety guidance.

---

## Low Issues

### L1 — Unused variable `secret` in `authenticate()`

Extracts `secret = token[8:]` but verifies full `token`. Dead code, confusing security audit.

### L2 — `gate_02_api_key.py` tests `/health` without auth, claims API key flow tested

Protected endpoint test accepts any non-401 as "may need schema".

### L3 — `messages` upsert in migration missing `updated_at` column

Same class as C7 if column absent (messages also lack `updated_at` in schema).

### L4 — Index naming drift vs older reviews

`idx_fact_embeddings_profile` exists; older PRD name `idx_fact_emb_profile` — cosmetic unless CI checks names.

### L5 — `upload_attachment` accepts `conversation_id` in path but ignores message existence

Even after C4 fix, no validation that conversation belongs to tenant before insert (RLS helps only after GUC set).

### L6 — Council review history marketing

README: *"15 rounds... unanimous approval"* while v3.0 audit finds 38 issues. Marketing ≠ engineering sign-off.

### L7 — jCodeMunch indexes 25/88 files

Docs (`docs/`, `reviews/`, `ROADMAP.md`) not in code index — acceptable, but doc/code drift escaped automated review.

---

## Documentation Integrity Scorecard

| Document | Accuracy | Notes |
|:---|:---:|:---|
| `README.md` | **D** | Quick start order wrong vs deploy script; pgvector contradiction |
| `ROADMAP.md` | **F** | Claims everything works; false |
| `docs/TECHNICAL_SPECIFICATION.md` | **D-** | Missing gates, broken markdown, auth header wrong |
| `docs/MIGRATION.md` | **F** | Describes nonexistent CLI and features |
| `docs/PRD-v1.3.md` | **C-** | Stale GUC names, superseded by v2.7 references elsewhere |
| `reviews/adversarial_review_v2.7.md` | **B** | Several findings fixed; superseded by this audit |

---

## What Improved Since v2.7 Review

| v2.7 Issue | Status |
|:---|:---|
| C1 Composite FK on edges | **Fixed** — `from_node_id`/`to_node_id` + composite FKs present |
| C2 MD5 advisory lock | **Fixed** — SHA-256 → 64-bit signed int |
| H3 feedback composite FKs | **Fixed** |
| M4 set_config documentation | **Partial** — in TECHNICAL_SPEC but tests still use wrong GUC |

Do not treat v2.7 "REJECT" as closed — new blockers exceed the fixed count.

---

## Fix Plan (Phased)

### Phase 0 — Stop the bleeding (1–2 days)

1. **C1** Add `sage_migrator` role + migration connection path; set `set_config('app.current_profile_id', ...)` per batch; grant `migration_state` writes to migrator only.
2. **C3** Replace all `sqlite3.Row.get()` with safe access in `hermes_ingest.py`.
3. **C4** Fix attachment route/schema to require valid `message_id`.
4. **C7/C8** Add `conversations.updated_at` OR remove from SQL; resolve profile by UUID not string `"default"`.
5. Update ROADMAP status to **NOT PRODUCTION READY** until Phase 2 gates pass.

### Phase 1 — Migration correctness (3–5 days)

1. **C2** Implement embedding migration (`.npy` loader + `fact_embeddings_384` batch upsert).
2. Align `docs/MIGRATION.md` CLI with argparse **or** implement documented flags.
3. Add post-migration verification: fact count **and** embedding count **and** spot-check vector norms.
4. **M4/M5** Harden ID mapping; explicit conflict targets on feedback upsert.

### Phase 2 — Test suite rebuild (3–4 days)

1. Delete/rename duplicate gate 01; renumber 1–10 to match spec **or** shrink spec to 10.
2. Fix all tests: `app.current_profile_id`, UUID profiles, valid fact inserts, embedding in search requests.
3. Implement `tests/run_all_gates.py` with fail-fast and env preflight.
4. Add **`gate_00_ddl_deploy.sh`**: deploy schema as superuser into ephemeral DB, assert FORCE RLS.

### Phase 3 — Server hardening (2–3 days)

1. **H1** Add `asyncio.Lock` per profile or move rate limit to Redis/nginx keyed by API key hash.
2. **H2** Use `contextvars` for request_id instead of mutating LogRecordFactory.
3. **H3/H4** Either implement server-side embedding generation for `query` or remove field; rename `similarity` → `distance` or return `1 - distance`.
4. **H6** Wrap ingest in explicit transactions per session.
5. **M6** Validate UUIDs at API boundary with 400 responses.

### Phase 4 — Documentation & config consolidation (1–2 days)

1. Pick **one** nginx config, **one** systemd unit; delete or symlink the other.
2. Fix TECHNICAL_SPEC markdown, gate list, auth header consistency.
3. Reconcile PRD to single version file.
4. Add `schema/verify_schema.sql` or remove reference.
5. Fix README dependency claim (pgvector-python is used — own it).

### Phase 5 — Security polish (ongoing)

1. Increase API key prefix entropy (16+ chars) or use prefix as hash prefix only.
2. Split pgaudit cluster config from schema deploy (document manual step).
3. Add CI: schema deploy + gate 00 + Python lint on `src/`.

---

## Acceptance Criteria (Re-audit Checklist)

- [ ] `python3 src/sage_migrate.py --dry-run --profile <valid-uuid>` completes without SQL errors against live PG
- [ ] Full migration preserves row counts **and** embedding counts
- [ ] `python3 src/hermes_ingest.py ...` completes on real Hermes `state.db`
- [ ] Attachment upload succeeds with valid message FK
- [ ] All gates pass via `tests/run_all_gates.py` against one documented DSN/database name
- [ ] No doc references CLI flags or files that do not exist
- [ ] ROADMAP status reflects reality

---

## Methodology Notes

- Repository indexed via `jcodemunch-mcp index /home/tristen/projects/sage-postgres-local` (111 symbols, 25 code files).
- Symbol discovery via `SQLiteIndexStore.load_index("3s10", "sage-postgres")` and targeted `get_file_content()`.
- Runtime verification: `sqlite3.Row.get()` AttributeError, pytest collection (0 tests — gates are scripts, not pytest).

---

*Reviewers: Ponytail, Pocock, Karpathy, Thermonuclear, Document Skeptic*  
*Next step: Execute Phase 0, then re-run this audit against fixes.*
