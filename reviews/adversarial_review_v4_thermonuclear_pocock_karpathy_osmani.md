# SAGE v2.0 — Thermonuclear Review v4 (Pocock · Karpathy · Osmani)

**Date:** 2026-06-29  
**Scope:** Working tree on `main` + uncommitted session fixes (~636 insertions across 20 files)  
**Base commit:** `c6bcf38`  
**Method:** Full re-read of `src/`, `schema/`, `tests/`, CI workflow; offline pytest (32 passed); cross-check against `adversarial_review_v3.3_full_audit.md` and `ponytail_thermonuclear_review.md`  
**Personas:** Thermonuclear (malice + ops), **Matt Pocock** (parse don't validate), **Andrej Karpathy** (readability, fix at source), **Addy Osmani** (measure, ship, perf discipline)

---

## Executive Summary

| Severity | v3.3 (pre-fix) | v4 (current tree) | Delta |
|:---|:---:|:---:|:---|
| **Critical** | 6 | **2** | −4 fixed locally |
| **High** | 14 | **9** | −5 fixed/improved |
| **Medium** | 12 | **11** | −1 fixed, +2 new |
| **Low** | 8 | **7** | −1 |

### Verdict: **CONDITIONAL REJECT — staging only**

The session fixed real ship-blockers (migration `table_map`, auth prefix, REDACT policy, FK namespaces, `guard_json`, per-profile checkpoints, HTTP IDOR tests, CI Postgres gates). **None of it is merged or deployed.** Production bar remains `run_all_gates.py --require-live` on a real host with TLS, pgAudit, and migration fixtures — not “32 pytest passed in CI.”

### What actually got fixed (credit where due)

| ID | Issue | Status |
|:---|:---|:---|
| C1 | `table_map` NameError | ✅ `STORE_TABLE_MAP` hoisted |
| C2 | 8 vs 16 char API prefix | ✅ `API_KEY_PREFIX_LEN = 16` |
| C3 | `REDACT` dead | ✅ `guard_text` returns redacted text |
| C4 | PII in metadata/tool_calls | ✅ `guard_json` on persist paths |
| C5 | `as_uuid` FK namespaces | ✅ `_REF_LABELS` in `coerce_uuid` |
| C6 | Profile INSERT under RLS | ✅ `create_sage_profile()` |
| H1 | Auth oracle messages | ✅ unified `"Invalid API key"` |
| H3 | Search unthrottled | ✅ `check_rate_limit` on search |
| H8 | No HTTP IDOR tests | ✅ `test_tenant_http_isolation.py` |
| H10/H11 | Hermes ingest atomicity | ✅ single `transaction()` + xact lock |
| H12 | Global migration checkpoints | ✅ `(profile_id, store, version)` PK |
| H4 | Trivial PII bypass | ⚠️ improved (Luhn, JWT, PEM, evasion normalize) |
| H7 | Attachment blind BYTEA | ⚠️ partial (`scan_attachment`, not full binary) |
| M8 | Message sequence race | ✅ `FOR UPDATE` on conversation |

---

## THERMONUCLEAR — Remaining Showstoppers

### T1 — Fixes exist only in an uncommitted working tree

**Severity:** CRITICAL (process)  
**Evidence:** `git status` shows 20 modified + 7 untracked files; `origin/main` still at `c6bcf38`.  
**Impact:** Anyone pulling `main` gets v3.3 REJECT state. PRs #1–#3 still open; **PR #2 explicitly re-shortens prefix to 8 chars** — merge conflict with C2 fix.  
**Fix:** Land fixes as reviewed commits; close or rebase conflicting PRs before any deploy narrative.

---

### T2 — `verify_api_key()` still exfiltrates Argon2 hashes to `sage_app`

**Severity:** CRITICAL (security)  
**File:** `schema/07_roles.sql:40-47`, `src/sage_mcp_server.py:358-370`  
**Issue:** `SECURITY DEFINER` returns `api_key_hash` to the application tier. `stored_hash = ""` in `finally` is **security theater** — the hash already crossed the trust boundary; SQLi, heap dump, or debugger still win.  
**Attack:** Prefix enumeration (mitigated but not eliminated at 16 chars) → offline Argon2 crack.  
**Fix:** Argon2 verify inside Postgres (extension) or dedicated auth sidecar with hash never leaving DB process. Minimum: separate DB role that only executes a `BOOLEAN verify_api_key(prefix, token)` definer function returning no secret material.

---

### T3 — Hermes `text_hash` / guarded `text` dedup drift (M10) still live

**Severity:** HIGH  
**File:** `src/hermes_ingest.py:287-293`  
**Issue:** `text_hash` comes from `SectionParser` **pre-guard** (`section["hash"]` on raw content). `text` is post-`guard_text()`. Under `REDACT`, hash points at raw PII fingerprint while stored text is redacted → duplicate rows or missed dedup.  
**Repro:**

```python
# hash from "alice@example.com", text stored as "[REDACTED-EMAIL]"
```

**Fix:** `text_hash = sha256(guarded_text.lower().strip())` always, single source of truth.

---

### T4 — `fact_type` API contract ≠ database contract

**Severity:** HIGH  
**Files:** `src/sage_mcp_server.py:143` (`pattern=r"^[a-z_]+$"`), `schema/03_semantic.sql:8` (`CHECK ... IN ('agent_memory', ...)` )  
**Issue:** API accepts any `[a-z_]+` (e.g. `totally_made_up`). Postgres rejects → `asyncpg.PostgresError` → **503**, not 422. Clients can't distinguish bad input from outage.  
**Fix:** Pydantic `Literal` or `Enum` matching DB CHECK; map 23514 → 422 in handler.

---

### T5 — Migration advisory lock is session-scoped, not transaction-scoped

**Severity:** HIGH  
**File:** `src/sage_migrate.py:441-518`  
**Issue:** `pg_advisory_lock` + manual `unlock` in `finally`. Hermes correctly uses `pg_advisory_xact_lock`; migrate does not. Crash between lock and unlock holds lock until session dies.  
**Fix:** `pg_advisory_xact_lock` inside batch transaction; delete unlock path.

---

### T6 — BYTEA attachments still accept arbitrary binary payloads

**Severity:** HIGH  
**File:** `src/sage_mcp_server.py:871-914`  
**Issue:** H7 “fix” scans text-like MIME and 4KB header heuristics. `application/pdf`, `image/png`, encrypted blobs, malware — all pass. No ClamAV, no magic-byte allowlist, no per-tenant quota beyond 10MB.  
**Fix:** MIME allowlist + async scan queue, or reject non-text attachments until scanner exists.

---

## MATT POCOCK — Parse, Don't Validate (Kills)

> *"If you're validating at runtime what you could have parsed at the boundary, you've already lost."*

### P1 — `fact_type: str` with regex is a validator, not a parser

**Kill:** `Field(pattern=r"^[a-z_]+$")` accepts strings the database will never store. **Parse** into `FactType` enum at the HTTP boundary; invalid variants are unrepresentable in the type system.

### P2 — `tool_calls: list[dict]` is `Any` wearing a moustache

**Kill:** `AppendMessageRequest.tool_calls` accepts arbitrary JSON shapes. PII guard walks strings but not structure. Define `ToolCall` model (`id`, `type`, `function.name`, `function.arguments`) or `JsonValue` recursive type with depth cap.

### P3 — `metadata: dict` on three request models without schema

**Kill:** `StoreRequest`, `CreateConversationRequest`, `AppendMessageRequest` all take unbounded-key dicts (AppendMessage still has **no size cap** — M2/M3 regression vs Store). Parse into `Metadata = dict[str, str | int | float | bool | None]` with `max_length` on keys, or forbid nested dicts.

### P4 — Bearer token remains a raw `str` through eight layers

**Kill:** `authenticate()` returns `str` profile_id but accepts unbounded `token` with only `len(token) <= 16` check. Parse into `ApiKeyToken` NewType with validated length/format before any DB call.

### P5 — `except Exception` on Argon2 verify swallows real bugs

**File:** `sage_mcp_server.py:365-368`  
**Kill:** `except Exception` converts library bugs, encoding errors, and OOM into `401 Invalid API key`. Catch `argon2.exceptions.VerifyMismatchError` only; let infrastructure exceptions become 503 with request_id.

### P6 — SQL `LIMIT $` + dynamic param index is stringly-typed SQL

**File:** `memory_search` builds `LIMIT $` + `str(len(params))`. Works today; not a parsed query plan. Two static queries (`with_fact_type` / `without`) or a tiny builder returning `(sql, params)` typed tuple — not f-string assembly.

### P7 — `SELECT * FROM verify_api_key($1)` 

**Kill:** Star-select returns columns callers don't need. Parse row into `AuthLookup(profile_id: UUID)` — hash should not be in the type at all (see T2).

---

## ANDREJ KARPATHY — Readability & Fix at Source (Kills)

> *"The best fix is the one where you read one file top-to-bottom and the whole system makes sense."*

### K1 — `sage_mcp_server.py` is a ~970-line monolith

**Kill:** Auth, rate limiting, memory CRUD, episodic CRUD, attachments, PII wrappers, and DB lifecycle in one module. **Split:** `auth.py`, `memory_routes.py`, `episodic_routes.py`, `deps.py`. One file should answer one question.

### K2 — Duplicate transaction primitives

**Kill:** `db_transaction()` in server and `tenant_transaction()` in `sage_db.py` do the same `set_config` dance. Hermes uses one; server uses the other. Pick one module, delete the other.

### K3 — `guard_sensitive_text` / `guard_sensitive_json` / `guard_sensitive_attachment` triple-wrap

**Kill:** Three functions that map `PiiRejectionError` → `HTTPException`. One `guard_http(field, value)` decorator or middleware hook; keep `sage_guard` HTTP-agnostic.

### K4 — Hash-at-source for API keys never happened

**Kill:** Band-aid `stored_hash = ""` instead of moving verify into DB. Karpathy rule: if the problem is "hash crosses boundary," don't add comments — change the boundary.

### K5 — `hermes_ingest.py` nested transactions are hard to reason about

**Kill:** Outer `pg_conn.transaction()` + inner `tenant_transaction()` savepoints. Works in Postgres but **unreadable**. Document nesting invariant in one comment block or flatten to single transaction with explicit `set_tenant` calls.

### K6 — Migration `transform_row` is a 90-line elif chain

**Kill:** Data-driven dict `STORE_TRANSFORMERS[store_name]` or small functions per store. The elif chain will grow every migration version.

### K7 — Docs still lie (fix at source = fix docs same commit)

**Kill:** `docs/PRD-v1.3.md` says bcrypt; code uses Argon2id. `adversarial_review_v3.3` is stale but linked from `reviews/README.md` as "latest." Documentation drift is a readability bug.

---

## ADDY OSMANI — Measure, Ship, Perf Discipline (Kills)

> *"Don't optimize what you haven't measured. Don't ship gates that don't gate."*

### O1 — HNSW gate target `50ms` is arbitrary

**File:** `tests/gate_07_hnsw_perf.py:15`  
**Kill:** No baseline from `scripts/bench_memory.py` in CI. Gate passes on 10 facts with `0.01` coefficients — not HNSW regime. **Measure:** record p50/p95 on 10k facts; set threshold from data + 20% headroom.

### O2 — `scripts/bench_*.py` exist but don't gate anything

**Kill:** Benchmarks are orphan scripts. Wire `bench_auth` p99 and `bench_memory` QPS into CI as informational artifacts (not hard fail) until baseline exists.

### O3 — CI runs subset of gates; `run_all_gates.py --require-live` never runs in GitHub Actions

**Kill:** Gates 00, 05, 09 still skip. `run_all_gates.py` with `--require-live` is the documented production bar but CI runs hand-picked steps. One workflow job: `SAGE_GATES_REQUIRE_LIVE=1 python3 tests/run_all_gates.py --require-live` after server start — accept explicit skips only for pgAudit/TLS with documented reason.

### O4 — Gate 06 dry-run on **empty** `tests/fixtures/empty_sage/` proves almost nothing

**Kill:** Migrator connects, acquires lock, reads zero rows, exits 0. Doesn't exercise `transform_row`, FK mapping, or checkpoint write. **Measure:** minimal SQLite fixture with 3 rows per store committed in repo.

### O5 — Gate 07 pollutes shared DB without cleanup

**Kill:** Inserts facts/embeddings for `SAGE_TEST_PROFILE` and never deletes. Repeated CI runs bloat `sage_ci`. `finally: DELETE FROM facts WHERE profile_id = $1` (cascade embeddings).

### O6 — PII guard expanded without false-positive telemetry

**Kill:** H4 added Luhn, JWT, PEM, spaced SSN — no corpus of agent-memory phrases measured against reject rate. **Ship discipline:** log `pii_rejected` metric with `field` and `kind` (no content); review FP rate before `reject` in prod.

### O7 — Rate limiter is O(n) list scan per request

**File:** `check_rate_limit` pops old timestamps linearly. At 1000 RPM fine; at scale, use sliding window counter or Redis (already warned for `SAGE_WORKERS > 1`). Don't optimize prematurely — **measure** first under `bench_auth` load.

---

## MEDIUM (Thermonuclear sweep)

| ID | File | Issue |
|:---|:---|:---|
| M1 | `sage_mcp_server.py:79` | `SAGE_ENV` loaded, never enforced (prod misconfig undetected) |
| M2 | `AppendMessageRequest` | `metadata`, `tool_calls`, `reasoning` unbounded (Store has cap) |
| M3 | `memory_store` upsert | `WHERE` clause on conflict skips embedding update when only embedding changes |
| M4 | `gate_02` | `seed_profiles` still uses fake `'hash_a'` strings — not valid Argon2 |
| M5 | `lint_tenant_boundary.py` | v1 still allows `pool.acquire()` without checking chained calls |
| M6 | `pii_guard.py` | `\b\d{13,19}\b` + Luhn may FP on innocuous numeric IDs in logs |
| M7 | `reviews/README.md` | Indexes v3.3 as latest; v4/session fixes undocumented |
| M8 | `deploy_schema.sh` | No migration path for existing `migration_state` (PK change = drop table) |
| M9 | `test_server_security` | Skips without `SAGE_TEST_DSN`; no default CI failure if DSN unset in job |
| M10 | `gate_08` | 100ms health SLA flakes on shared GitHub runners |
| M11 | PR #2 | Open PR conflicts with prefix-16 fix — process debt |

---

## LOW

| ID | Issue |
|:---|:---|
| L1 | `stored_hash = ""` comment pretends to address H2 |
| L2 | `gate_10` run twice in CI flow (pytest + HTTP gate) — redundant not harmful |
| L3 | FastAPI TestClient deprecation warning — migrate to httpx2 |
| L4 | `scripts/bench_auth.py` referenced nonexistent `api_keys` table (per v3.3 L8) — verify still broken |
| L5 | jCodeMunch index stale vs working tree |
| L6 | `create_sage_profile` ON CONFLICT DO NOTHING hides name collision |
| L7 | Negative tests for `fact_type` enum mismatch missing |

---

## Fix Priority (Thermonuclear × Council)

### Phase 0 — Before merge (1 day)

1. **T1** — Commit and land session fixes; resolve PR #2 prefix conflict  
2. **T3** — Hermes hash after guard  
3. **T4** — `FactType` enum + 422 mapping  
4. **T5** — `pg_advisory_xact_lock` in migrate  

### Phase 1 — Before prod traffic (1 week)

5. **T2** — Hash never leaves DB (new SQL function)  
6. **P3** — Cap AppendMessage metadata  
7. **O3/O4** — Real migration fixture + `run_all_gates --require-live` in CI  
8. **O5** — Gate 07 cleanup  

### Phase 2 — Maintainability (when staffed)

9. **K1/K2** — Split server module  
10. **P2** — Typed tool_calls  
11. **O1/O2** — Benchmark-driven thresholds  

---

## Cross-Persona Scoreboard

| Lens | Grade | One-liner |
|:---|:---|:---|
| **Thermonuclear** | D+ | Blockers fixed locally; hash exfil + unmerged code keep REJECT for prod |
| **Pocock** | C− | Pydantic at boundary helps; `dict`, `except Exception`, and fact_type regex violate parse-don't-validate |
| **Karpathy** | C | Logic clearer than v3.3; monolith + dual transaction helpers + doc drift hurt readability |
| **Osmani** | C+ | CI much better than v3.3; gates still measure little; benchmarks not wired |

---

## Production Bar (unchanged)

```bash
# On deployment server with Postgres, TLS, pgAudit, real SAGE_DIR:
tests/run_all_gates.py --require-live   # must exit 0
```

CI green ≠ production certified.

---

*Reviewers: Thermonuclear, Matt Pocock (type contracts), Andrej Karpathy (source/readability), Addy Osmani (measurement/shipping)*
