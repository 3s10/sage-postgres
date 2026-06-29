# SAGE v2.0 — Adversarial Code & Document Audit v3.3

**Date:** 2026-06-28  
**Repo:** `3s10/sage-postgres` @ `c6bcf38`  
**Method:** Fresh clone pull → jCodeMunch index (281 symbols, 48 files) → dual adversarial subagent review → orchestrator verification with repro commands  
**Prior art:** `adversarial_review_v3.2_skills_full_audit.md`, council fix plans r1–r6, PR #1–#3 merges

---

## Executive Summary

| Severity | Count | New since v3.2 |
|:---|:---:|:---|
| **Critical** | 6 | +1 (`table_map` NameError blocks all migration) |
| **High** | 14 | +2 |
| **Medium** | 12 | — |
| **Low** | 8 | — |

**Verdict: REJECT for production.**

PR #1–#3 merged real fixes (qualified `SAFE_DB_FUNCTIONS`, `pg_advisory_xact_lock`, PII guard `ValueError` on `None`), but three **ship-blocking regressions** remain in HEAD:

1. **Migration cannot run** — `migrate_store()` raises `NameError: table_map` on first call.
2. **Auth is broken for documented deploy** — server looks up 8-char prefix; schema/docs/migrate store 16-char prefix.
3. **`SAGE_PII_POLICY=redact` is dead code** — redacted output is thrown away; policy rejects instead.

The validation gate suite still prints **"ALL GATES PASSED"** with zero live services. That is certification theater, not proof.

---

## Methodology

1. **Pull:** `git fetch && git pull` on `/home/tristen/projects/sage-postgres-local` → HEAD `c6bcf38`.
2. **Index:** `python3 -m jcodemunch_mcp delete-index 3s10/sage-postgres` then `index /home/tristen/projects/sage-postgres-local` → 281 symbols, 48 files @ `c6bcf38`.
3. **Adversarial review:** Two fresh-context reviewers (security + ops/migration) with issues-only prompts; orchestrator re-read artifact text and reproduced critical findings before inclusion.
4. **Skills applied:** doubt-driven-development (adversarial, not validating), code-review-and-quality (Correctness + Security axes), security-and-hardening (STRIDE at trust boundaries).

**Repro commands used:**

```bash
# REDACT policy broken
PYTHONPATH=src python3 -c "
from sage_guard import guard_text
from pii_guard import PiiPolicy
guard_text('Contact alice@example.com', policy=PiiPolicy.REDACT)
"  # → PiiRejectionError

# as_uuid FK namespace mismatch
PYTHONPATH=src python3 -c "
from sage_migrate import as_uuid
print(as_uuid('1', label='node') == as_uuid('1', label='from_node_id'))
"  # → False

# Gates pass with everything skipped
python3 tests/run_all_gates.py  # → ALL GATES PASSED (skipped gates allowed)
```

---

## CRITICAL

### C1 — `migrate_store()` crashes immediately (`NameError: table_map`)

**File:** `src/sage_migrate.py:424`  
**Issue:** `migrate_store()` references module-level `table_map` that exists only inside `fetch_sqlite_batch()` (line 195) and `verify_migration()` (line 590).  
**Failure:** Any migration attempt dies before reading SQLite or writing checkpoints. Dry-run included.  
**Fix:** Hoist `table_map` to module scope; add a unit test that calls `migrate_store()` with a temp SQLite file.

---

### C2 — API key prefix length mismatch (8 vs 16) breaks authentication

**Files:**
- `src/sage_mcp_server.py:84,310` → `API_KEY_PREFIX_LEN = 8`, lookup `token[:8]`
- `schema/01_profiles.sql:7`, `docs/DEPLOYMENT.md:132-133`, `README.md:82`, `src/sage_migrate.py:164` → store `api_key[:16]`

**Issue:** `verify_api_key(prefix)` does exact match on `api_key_prefix`. Server sends first 8 chars; DB holds first 16.  
**Failure:** Following official deploy docs yields profiles that **never authenticate**. Operators who truncate prefixes to 8 chars shrink searchable space to ~32 bits.  
**Fix:** Single canonical prefix length everywhere. Integration test: create profile via DEPLOYMENT script → `POST /api/v1/memory/store` succeeds.

---

### C3 — `SAGE_PII_POLICY=redact` is non-functional

**Files:** `src/sage_guard.py:34-38`, `src/pii_guard.py:77-85`  
**Issue:** `apply_policy(..., REDACT)` returns `(redacted_text, kinds)`. `guard_text()` raises `PiiRejectionError` whenever `kinds` is non-empty, discarding redacted output.  
**Repro:** `guard_text('alice@example.com', policy=PiiPolicy.REDACT)` → `PiiRejectionError`.  
**Failure:** Docs/ROADMAP advertise `redact` as a governance tier. It behaves identically to `reject` from the caller's perspective. Teams switch to `off` after false rejections.  
**Fix:** Return `cleaned` when policy is `REDACT`; only raise on `REJECT`. Add test.

---

### C4 — PII smuggled through unguarded JSON and auxiliary fields

**Files:** `src/sage_mcp_server.py:513,749,838-841`; `src/sage_migrate.py:306,321,338,351,365,368`  
**Issue:** `guard_sensitive_text()` runs on primary text fields only. `metadata`, `tool_calls`, `properties`, `title`, `source`, `tool_call_id`, `tool_name` persist without scanning.  
**Exploit:** `POST /memory/store` with `text: "harmless"` and `metadata: {"ssn": "123-45-6789"}` stores full PII. Attachments (BYTEA) bypass text guard entirely.  
**Fix:** Recursive `guard_json()` on all persist-bound dict/list fields before INSERT.

---

### C5 — Migration FK mapping uses inconsistent `as_uuid` namespaces

**File:** `src/sage_migrate.py:75-83,317-318,358,377-379`  
**Issue:** `as_uuid(id, label=...)` embeds `label` in the uuid5 namespace. Parent rows use `label="node"`; edge endpoints use `label="from_node_id"` / `"to_node_id"`; messages use `label="conversation_id"` vs conversations `label="conversation"`.  
**Repro:** `as_uuid('1', label='node') != as_uuid('1', label='from_node_id')`.  
**Failure:** Non-UUID legacy SQLite IDs produce edge/message/feedback FK targets that do not match parent rows → FK violations or dangling graph.  
**Fix:** One namespace per entity type regardless of column name (`label="node"` for all node references).

---

### C6 — `profiles` RLS blocks `--create-profile` migration path

**Files:** `schema/01_profiles.sql:19-25`, `src/sage_migrate.py:168-178`  
**Issue:** `FORCE ROW LEVEL SECURITY` with only a `FOR SELECT` policy. No INSERT policy for `sage_schema_owner` or migrator.  
**Failure:** `--create-profile` via `SAGE_SCHEMA_DSN` fails on `INSERT INTO profiles` unless role bypasses RLS. Documented tenant provisioning path is broken.  
**Fix:** `SECURITY DEFINER` profile-creation function, or explicit INSERT policy for schema owner.

---

## HIGH

### H1 — Authentication oracle via distinct error messages

**File:** `src/sage_mcp_server.py:316,324`  
`"Invalid API key prefix"` vs `"Invalid API key"` reveals whether an 8-char prefix exists. Enables prefix enumeration before Argon2 work.

### H2 — `verify_api_key()` returns password hashes to application tier

**Files:** `schema/07_roles.sql:40-52`, `src/sage_mcp_server.py:314-322`  
Any compromised `sage_app` connection or SQLi yields Argon2 hashes for offline cracking. Combined with H1, enumeration yields crack targets.

### H3 — `/memory/search` has no rate limiting

**File:** `src/sage_mcp_server.py:442-478`  
Vector HNSW queries run unthrottled while store/retrieve endpoints call `check_rate_limit()`. Authenticated DoS vector.

### H4 — Regex-only PII guard trivially bypassed

**File:** `src/pii_guard.py:22-61`  
Misses undelimited SSNs, spaced digits, homoglyphs, base64 secrets, JWTs, PEM blocks. No Luhn on cards (ponytail comment acknowledges). JSON-nested PII (C4) compounds this.

### H5 — `GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO sage_app`

**File:** `schema/07_roles.sql:19`  
Any future `SECURITY DEFINER` function in `public` becomes callable by app role.

### H6 — `sage_migrator` can read all profile credential material

**File:** `schema/07_roles.sql:32`  
`GRANT SELECT ON profiles TO sage_migrator` exposes every `api_key_hash` and `api_key_prefix`.

### H7 — Attachment uploads store arbitrary binary without inspection

**File:** `src/sage_mcp_server.py:847-888`  
No MIME verification, secret scanning, or malware checks on BYTEA payloads.

### H8 — No HTTP-layer cross-tenant isolation tests

**Files:** `tests/test_server_security.py`, `tests/gate_02_rls_isolation.py`  
RLS tested via direct SQL only. No test that tenant A's API key cannot retrieve/delete tenant B's `fact_id` or attach to B's messages. IDOR regressions ship green.

### H9 — Security tests skip by default in CI

**Files:** `tests/test_server_security.py`, `tests/conftest.py`, `.github/workflows/ci.yml`  
All security tests gated on `SAGE_TEST_DSN`. CI runs unit tests only; live security properties never exercised on merge.

### H10 — `hermes_ingest.py` defines advisory lock but never calls it

**File:** `src/hermes_ingest.py:107-110` (defined), no call sites  
Concurrent ingests for same profile can interleave session/message/fact writes.

### H11 — Hermes ingest has no all-or-nothing transaction

**File:** `src/hermes_ingest.py:419-435`  
Failure after step 1 leaves conversations without messages/facts. Re-run may not repair orphans.

### H12 — `migration_state` is global, not per-profile

**File:** `schema/06_migration_state.sql:4-11`  
Second profile migration resumes from another tenant's checkpoint → skipped rows or wrong completion flag.

### H13 — Gate 02 profile seeding fails silently

**File:** `tests/gate_02_rls_isolation.py:13-33,49`  
`seed_profiles()` catches errors, prints WARN, test continues. May assert isolation on empty/wrong data.

### H14 — Post-migrate verification is row-count only

**File:** `src/sage_migrate.py:606-618`  
`semantic_facts` dedup on `(profile_id, text_hash)` makes count comparison meaningless. FK mis-mapping can pass counts while graph links are wrong.

---

## MEDIUM

| ID | File | Issue |
|:---|:---|:---|
| M1 | `sage_mcp_server.py:121-124,449` | `/memory/search` accepts `embedding=None` → Postgres error → 503 |
| M2 | `sage_mcp_server.py:174,749` | Episodic `metadata` has no size cap (store caps at 64 KB) |
| M3 | `sage_mcp_server.py:186-187` | `reasoning`, `notes`, `tool_calls` unbounded |
| M4 | `sage_mcp_server.py:389-396` | All `PostgresError` → 503; FK/RLS violations indistinguishable from outage |
| M5 | `sage_mcp_server.py:72-76,329` | Rate limit backend env var checked but no backend implemented |
| M6 | `sage_mcp_server.py:737-749` | `create_conversation` `title`/`source` bypass PII guard |
| M7 | `sage_mcp_server.py:143` vs `schema/03_semantic.sql:8` | API `fact_type` regex wider than DB CHECK enum |
| M8 | `sage_mcp_server.py:825-842` | `append_message` sequence race (`MAX+1` without lock) |
| M9 | `hermes_ingest.py:213-217` | Message metadata built from raw SQLite columns without guard |
| M10 | `hermes_ingest.py:281-287` | `text_hash` computed pre-guard; stored text post-guard → dedup drift |
| M11 | `sage_migrate.py:209-211` | Resume checkpoint uses string `id > ?` — fragile for mixed ID formats |
| M12 | `scripts/lint_tenant_boundary.py:72-80` | `pool.acquire()` on allowlist; chained calls not checked |

---

## LOW

| ID | File | Issue |
|:---|:---|:---|
| L1 | `sage_mcp_server.py:79` | `SAGE_ENV` loaded, never enforced |
| L2 | `sage_mcp_server.py:307` | Min token length 16 leaves only 8 chars after 8-char prefix |
| L3 | `sage_mcp_server.py:759` | `get_messages` accepts negative `offset` |
| L4 | `sage_mcp_server.py:195` | `size_bytes` not validated against `len(data)` |
| L5 | `schema/06_migration_state.sql:16` | `sage_app` can SELECT migration checkpoints (ops leak) |
| L6 | `schema/07_roles.sql:6-7` | Graph tables granted to `sage_app` with no HTTP surface |
| L7 | `tests/test_guard.py` | Two tests; no REDACT, metadata bypass, or attachment coverage |
| L8 | `scripts/bench_auth.py:25-28` | Seeds nonexistent `api_keys` table |

---

## Validation Gate Theater (Process Finding)

**Files:** `tests/run_all_gates.py`, `tests/gate_common.sh`

`gate_skip()` exits **0** unless `SAGE_GATES_REQUIRE_LIVE=1`. Default `run_all_gates.py` prints **"ALL GATES PASSED"** when Gates 00–09 skip due to missing Postgres, server, TLS, `SAGE_DIR`, etc.

Observed this session:

```
python3 tests/run_all_gates.py
# → ALL GATES PASSED (skipped gates allowed — use --require-live for production)
```

The `skipped` list in `run_all_gates.py:46` is **never printed**. Operators and CI see green while certifying nothing.

**Production bar (documented):** `tests/run_all_gates.py --require-live` exits 0 on deployment server with all services running. That bar is correct; the default path is misleading.

---

## Fix Priority (Ordered)

### Phase 0 — Unblock (same day)

1. **C1** — Hoist `table_map`; smoke-test `sage_migrate.py --dry-run`
2. **C2** — Align prefix length (recommend 16 everywhere; update server constant + comment at line 295)
3. **C3** — Fix `guard_text` REDACT branch + test
4. **C5** — Normalize `as_uuid` labels for FK references

### Phase 1 — Security (before any prod traffic)

5. **C4** — `guard_json()` on all persist paths
6. **H1** — Single auth failure message
7. **H3** — Rate limit on search
8. **H8** — Two-profile HTTP IDOR integration tests
9. **C6** — Profile creation RLS path

### Phase 2 — Ops confidence

10. **H9** — Ephemeral Postgres in CI; security tests always run
11. **H12** — Per-profile migration checkpoints
12. **H10/H11** — Hermes ingest transaction + lock
13. Gate runner: print skipped gates; fail CI unless `--allow-skip`

---

## Cross-Model Note

Per doubt-driven-development: single-model adversarial review complete. Cross-model second opinion (Gemini CLI, Codex CLI) was not invoked — say the word if you want that run.

---

## Index Metadata

- jCodeMunch repo: `3s10/sage-postgres`
- Indexed path: `/home/tristen/projects/sage-postgres-local`
- Git HEAD: `c6bcf38d29f6ada131ec8d0277dfae3d458626a6`
- Symbols: 281 | Files: 48 | Languages: python (26), sql (10), bash (9)
