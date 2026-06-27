# SAGE v2.7 Code Review — Adversarial Audit
**Date:** 2026-06-27
**Scope:** All source files in `src/`, `schema/`, `config/`, `tests/`, `docs/`
**PRD Version:** v2.7 (Council-Approved)

---

## Methodology

Four personas reviewed the codebase independently:
1. **Ponytail** (Lazy Senior Dev): Find unnecessary complexity, missing edge cases
2. **Pocock** (Type Safety Purist): Parse don't validate, exhaustive error handling
3. **Karpathy** (Readability Maximalist): One file should be readable, fix at source
4. **Thermonuclear** (Adversarial Auditor): Find every hole, assume malice

---

## Executive Summary

| Severity | Count | Categories |
|:---|:---:|:---|
| Critical | 2 | Composite FK mismatch, migration MD5 advisory lock |
| High | 3 | Missing RLS check function, incomplete migration, missing feedback FK |
| Medium | 4 | Schema drift from PRD, missing index, config inconsistency, docs gap |
| Low | 3 | Style, logging, comments |

**Verdict:** REJECT — 2 critical issues must be fixed before LLM Council submission.

---

## Critical Issues

### C1: Schema Composite FK Mismatch (edges → nodes)
**File:** `schema/02_graph.sql`  
**Thermonuclear finding:** The `edges` table has `source_node_id` and `target_node_id` as column names, but the composite FKs reference `id` on `nodes`. However, the PRD v2.7 specifies `FOREIGN KEY (source_node_id, profile_id) REFERENCES nodes(id, profile_id)` but the actual `edges` table defines `from_node_id` and `to_node_id`, NOT `source_node_id`/`target_node_id`.

**Current code:**
```sql
CREATE TABLE edges (
    from_node_id UUID NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
    to_node_id UUID NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
    -- Missing composite FKs entirely!
);
```

**PRD requires:**
```sql
CREATE TABLE edges (
    source_node_id UUID NOT NULL,
    target_node_id UUID NOT NULL,
    FOREIGN KEY (source_node_id, profile_id) REFERENCES nodes(id, profile_id),
    FOREIGN KEY (target_node_id, profile_id) REFERENCES nodes(id, profile_id),
);
```

**Fix:** Rename columns to match PRD and add composite FKs.

---

### C2: Migration Uses Non-Deterministic Advisory Lock
**File:** `src/sage_migrate.py` line 68  
**Pocock finding:** `hashlib.md5(f"sage_v2_{store_name}".encode()).hexdigest()` is used as an advisory lock key, but:
1. MD5 is not collision-resistant (not a security issue here, but semantically wrong)
2. `hexdigest()` returns a string, not an integer — PostgreSQL `pg_advisory_lock()` requires a 64-bit integer
3. No salt or version component means concurrent migrations of different versions may collide

**Fix:** Use SHA-256 → first 8 bytes → signed 64-bit int, with version component.

---

## High Issues

### H1: No RLS Check Function for app.current_profile_id
**File:** `schema/` (all RLS policies)  
**Pocock finding:** All RLS policies use `NULLIF(current_setting('app.current_profile_id', true), '')::UUID`. If the setting is not set (e.g., direct psql access), `current_setting(..., true)` returns empty string, `NULLIF` converts to NULL, and `NULL::UUID` is NULL. The policy `USING (profile_id = NULL)` evaluates to NULL, which in PostgreSQL RLS means "deny" (correct behavior). However, this is implicit and fragile.

**Recommendation:** Add an explicit `is_profile_set()` function that returns boolean, and use it in policies.

### H2: Migration Incomplete — No SHA-256 Row Checksums
**File:** `src/sage_migrate.py`  
**Karpathy finding:** The migration script claims "SHA-256 row checksums" in its docstring but only computes checksums for semantic store text content. No per-row checksum verification is performed for graph or episodic stores.

### H3: feedback Table Missing Composite FKs
**File:** `schema/05_feedback.sql`  
**Thermonuclear finding:** The `feedback` table has `fact_id UUID REFERENCES facts(id) ON DELETE SET NULL` but no `profile_id` component. This breaks tenant isolation for feedback → fact references. The PRD specifies composite FKs.

---

## Medium Issues

### M1: Schema Column Naming Drift from PRD
**File:** `schema/02_graph.sql`, `04_episodic.sql`  
**Ponytail finding:** Multiple column names differ from PRD v2.7:
- `nodes.node_type` vs PRD `label`
- `edges.weight` vs PRD no such column
- `conversations.started_at`/`ended_at` vs PRD no such columns
- `messages.finish_reason` vs PRD no such column

**Impact:** Code that expects PRD schema will fail. The code and PRD are out of sync.

### M2: Missing `idx_fact_emb_profile` Index
**File:** `schema/03_semantic.sql`  
**Pocock finding:** PRD specifies `CREATE INDEX idx_fact_emb_profile ON fact_embeddings_384(profile_id)` for RLS + HNSW performance, but the actual schema has `idx_fact_embeddings_384_hnsw` and `idx_fact_embeddings_profile` (different name). The PRD-specified index name is missing.

### M3: Server `SAGE_DSN` Default Inconsistent
**File:** `src/sage_mcp_server.py`  
**Ponytail finding:** Default DSN is `postgresql://sage_app@localhost/sage` but the app role should not be the migration role. The migration requires `sage_schema_owner`. Default should use `sage_app` (correct) but documentation should clarify.

### M4: TECHNICAL_SPECIFICATION.md Missing set_config Detail
**File:** `docs/TECHNICAL_SPECIFICATION.md`  
**Karpathy finding:** The critical `set_config(..., true)` change from Council Round 13 is not documented. Future readers will see `SET LOCAL` in old docs and be confused.

---

## Low Issues

### L1: Missing `NOT NULL` on edges.edge_type
**File:** `schema/02_graph.sql`  
Should be `NOT NULL` per PRD.

### L2: `from_node_id`/`to_node_id` Naming Inconsistent with PRD
**File:** `schema/02_graph.sql`  
PRD uses `source_node_id`/`target_node_id`.

### L3: `created_at`/`updated_at` Should Use `DEFAULT NOW()` Not `NOT NULL DEFAULT NOW()`
**File:** Multiple schema files  
Redundant `NOT NULL` when `DEFAULT` is present.

---

## Fixes Required Before Council Submission

| # | Issue | File | Fix |
|:---|:---|:---|:---|
| C1 | Composite FK mismatch | `02_graph.sql` | Rename columns, add composite FKs |
| C2 | Advisory lock non-deterministic | `sage_migrate.py` | SHA-256 → 64-bit int with version |
| H1 | RLS check function | All schema | Add `is_profile_set()` function |
| H2 | Missing row checksums | `sage_migrate.py` | Add per-row SHA-256 for all stores |
| H3 | feedback missing composite FK | `05_feedback.sql` | Add `profile_id` to FK |
| M1 | Column naming drift | Multiple | Sync with PRD v2.7 |
| M2 | Missing index name | `03_semantic.sql` | Add `idx_fact_emb_profile` |
| M4 | Docs missing set_config | `TECHNICAL_SPECIFICATION.md` | Document the change |

---

## Recommendations

1. **Fix C1 and C2 before any other work** — these are build-breaking
2. **Add a schema diff check** in CI: `psql -f schema/*.sql` then `\d` to verify
3. **Write a `gate_00_build_ddl.py`** that runs all schema files in order against a test database
4. **The codebase and PRD are drifting** — future changes must update BOTH simultaneously

---

*Reviewers: Ponytail, Pocock, Karpathy, Thermonuclear*  
*Date: 2026-06-27*  
*Next step: Fix findings, then LLM Council code review round*
