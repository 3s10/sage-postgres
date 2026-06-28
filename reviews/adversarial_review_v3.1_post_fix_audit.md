# SAGE v2.0 — Adversarial Code & Document Audit v3.1 (Post-Fix)

**Date:** 2026-06-28  
**Repo:** `3s10/sage-postgres` @ `a8d5e5f`  
**Method:** jCodeMunch index `3s10/sage-postgres` (181 symbols, 31 files, git `9195ce2`); targeted `get_file_content()` + doc cross-check  
**Personas:** Ponytail, Pocock, Karpathy, Thermonuclear, Document Skeptic, Process Auditor  
**Prior art:** `reviews/adversarial_review_v3.0_full_audit.md`, `reviews/council_round7_v3.0_verification.md`

---

## Executive Summary

| Severity | Count | Verdict |
|:---|:---:|:---|
| **Critical** | 4 | Still not deployable as documented |
| **High** | 10 | Fix before any production claim |
| **Medium** | 9 | Fix before external handoff |
| **Low** | 6 | Hygiene |

**Verdict: REJECT for production.** Phase 0–5 fixes closed many v3.0 blockers in *source*, but the **deployment path is still broken**, **PII governance is half-wired**, and **validation gates give false confidence**. Council Round 7 “unanimous approval” verified **7 of 38** sampled fixes — not a ship sign-off.

---

## What Actually Improved Since v3.0

| v3.0 Issue | Status | Evidence |
|:---|:---|:---|
| C1 Migration RLS / migrator role | **Mostly fixed in code** | `tenant_transaction()` + `sage_migrator` grants |
| C2 Embedding migration | **Implemented** | `migrate_embeddings()`, `.npy` loader |
| C3 `sqlite3.Row.get()` | **Fixed** | `sqlite_dict()` / `row_get()` in ingest |
| C4 Attachment FK | **Fixed** | Route requires `message_id` |
| C5 Gate theater | **Partially fixed** | Renumbered gates, `run_all_gates.py` — still no live proof |
| C6 MIGRATION.md drift | **Fixed** | CLI matches `argparse` |
| C7 `updated_at` missing | **Fixed** | `schema/04_episodic.sql` |
| C8 `--profile default` | **Fixed** | Name lookup + `--create-profile` |
| H4 `similarity` mislabel | **Fixed** | Returns `distance` + `score` |
| H12 pgvector denial | **Fixed** | README honest about deps |
| M9 `verify_schema.sql` | **Fixed** | Exists, invoked by deploy script |

**Do not treat v3.0 REJECT as closed.** New regressions and doc/process issues remain.

---

## Critical Issues (Ship-Blocking)

### C1 — systemd unit cannot start the server

**Files:** `config/sage-mcp.service`, `docs/DEPLOYMENT.md` §6  
**Thermonuclear**

```ini
WorkingDirectory=/opt/sage-mcp
Environment=PYTHONPATH=/opt/sage-mcp
ExecStart=/usr/bin/python3 -m uvicorn sage_mcp_server:app ...
```

Problems stacked:

1. Application modules live in **`src/`**, not repo root — `PYTHONPATH=/opt/sage-mcp` → `ModuleNotFoundError: sage_mcp_server`.
2. Deployment guide creates **`.venv`** and installs deps there, but systemd uses **`/usr/bin/python3`** (no venv, no deps).
3. `pii_guard` is a sibling import in `src/` — same path failure.

**Impact:** Following official deployment docs produces a service that **crash-loops on import**. Gates 03/08 skip when server unreachable — masking this entirely.

**Fix:** `ExecStart=/opt/sage-mcp/.venv/bin/uvicorn ...`, `Environment=PYTHONPATH=/opt/sage-mcp/src`, `WorkingDirectory=/opt/sage-mcp/src` (or package install).

---

### C2 — PII governance is documentation theater

**Files:** `src/pii_guard.py`, `src/sage_mcp_server.py`, `docs/DATA_GOVERNANCE.md`, `src/hermes_ingest.py`, `src/sage_migrate.py`  
**Document Skeptic**

DATA_GOVERNANCE describes a multi-layer PII program (profile tiers, per-profile `metadata.pii_policy`, agent sanitization). Reality:

| Path | PII guarded? |
|:---|:---:|
| `memory/store`, `batch_store` | ✅ `guard_sensitive_text()` |
| `append_message` content/reasoning | ✅ |
| **`memory/feedback`** query/expected/actual/notes | ❌ |
| **`hermes_ingest.py`** all text paths | ❌ |
| **`sage_migrate.py`** all migrated text | ❌ |
| Per-profile `profiles.metadata.pii_policy` | ❌ **Documented as “when implemented” but ROADMAP P0 implies done** |

Default `SAGE_PII_POLICY=reject` is **global env only**. Cloud and local agents on the same server share one policy knob — contradicts “profile separation” story.

**Fix:** Centralize `guard_sensitive_text()` in a shared module; apply to **every** persist path; implement profile metadata override or delete claims from DATA_GOVERNANCE.

---

### C3 — Validation gates certify nothing

**Files:** `tests/run_all_gates.py`, `tests/gate_01_schema_verify.py`, `tests/gate_08_health_probe.py`  
**Process Auditor**

| Problem | Example |
|:---|:---|
| Skip → exit 0 → “PASS” | Gate 01: no asyncpg → SKIP → success |
| No server → skip | Gate 08: connection refused → SKIP |
| No `--require-live` mode | `run_all_gates.py` prints “ALL GATES PASSED (or skipped)” |
| Missing coverage | No gate for `hermes_ingest`, attachments, PII, migration live run |
| Gate 02 seeds via `SAGE_SCHEMA_DSN` defaulting to `sage_app` | Profile INSERT may fail silently (`WARN`) then RLS test fails or vacuously passes |

README: *“must PASS before production”* — a laptop with no PostgreSQL **passes**.

**Fix:** Add `SAGE_GATES_REQUIRE_LIVE=1`; skipped gates = failure in CI/production mode; add gates 10–12 for ingest, attachment FK, PII reject.

---

### C4 — Council / HANDOFF misrepresent approval scope

**Files:** `HANDOFF.md`, `reviews/council_round7_v3.0_verification.md`  
**Process Auditor**

Round 7 prompt verified **7 inline snippets** (C1, C3, C4, C7, H4, H12, M9). Council said “APPROVE: all v3.0 fixes verified.”

Round 7 doc itself lists **remaining unverified** items (C2, C5, C6, C8, H1–H11). `HANDOFF.md` header: *“Council Round 7 unanimous approval”* without that caveat.

**Impact:** Organizational false confidence. This is how production incidents happen after “ council approved.”

**Fix:** Rename HANDOFF claims to “7-fix sample verified”; full closure requires v3.1 gate run on deployment server.

---

## High Issues

### H1 — `score = 1.0 - distance` is mathematically wrong

**File:** `src/sage_mcp_server.py` → `_search_hit()`

pgvector `<=>` on cosine ops returns **cosine distance** ∈ [0, 2] for normalized vectors, not [0, 1]. `score` can be **negative**. Clients using score for ranking/thresholds will mis-rank.

**Fix:** Document distance explicitly; set `score = max(0, 1 - distance)` or use inner product operator if you want similarity.

---

### H2 — `--create-profile` inserts fake credentials

**File:** `src/sage_migrate.py` → `resolve_profile_id()`

Creates profiles with `api_key_prefix='pending_prefix__'` and a **placeholder Argon2 hash**. Profile exists but is **unusable**; easy to forget before cutover.

**Fix:** Fail unless `--create-profile` also generates real key material, or don’t create profiles at all.

---

### H3 — Migration dry-run still false-passes RLS

**File:** `src/sage_migrate.py`

Dry-run never executes `tenant_transaction()` writes. A wrong DSN role, missing grants, or broken `set_config` path **only fails on live run**.

**Fix:** Dry-run mode that opens a transaction, attempts one-row insert + rollback per store.

---

### H4 — `pii_guard` regex: aggressive false positives

**File:** `src/pii_guard.py`

- `credit_card`: any 13–19 digit sequence — matches timestamps, IDs, long numbers.
- `ipv4`: matches version strings (`v1.2.3.4`), internal doc examples.
- `phone`: broad US pattern.

With default `reject`, legitimate agent memory gets **422** errors. Self-check only covers 3 samples.

**Fix:** Narrow patterns; add allowlist for known-safe formats; gate tests with false-positive corpus.

---

### H5 — CI does not enforce quality

**File:** `.github/workflows/ci.yml`

- `shellcheck ... || true` — **never fails**
- No `run_all_gates.py` against service container
- No import test of `sage_mcp_server` with correct PYTHONPATH

---

### H6 — `hermes_ingest.py` bypasses server PII layer

Bulk migration path for Hermes memories writes directly to PostgreSQL. Even with server PII reject, **ingest can load SSNs/emails** into shared memory.

---

### H7 — Embedding migration: silent partial import

**File:** `src/sage_migrate.py` → `migrate_embeddings()`

Missing `.npy` → skip with no aggregate failure unless counts mismatch at end — and mismatch only warns if `emb_dir.is_dir()`. Facts without embeddings **silently degrade search**.

---

### H8 — No attachment / binary content governance

**File:** `src/sage_mcp_server.py` → `upload_attachment()`

Accepts arbitrary `BYTEA` with no MIME allowlist, virus scanning, or size quota per tenant. 10MB × many agents = DoS vector.

---

### H9 — `verify_api_key` prefix enumeration surface unchanged

16-char prefix is better than 8, but still prefix-only DB lookup before Argon2. Timing side-channels between prefix-miss and hash-fail not constant-time.

---

### H10 — PRD v1.3 still marked “Production-Ready”

**File:** `docs/PRD-v1.3.md` line 6

Contradicts README/ROADMAP “not production-ready until gates pass.” Stale requirements doc is a liability in audits.

---

## Medium Issues

### M1 — `HANDOFF.md` HEAD stale (`3eac972` vs `a8d5e5f`)

Session doc not updated after subsequent commits (server deployment docs, PII governance).

### M2 — `DATA_GOVERNANCE.md` promises nginx IP allowlist “(future)”

No issue tracker link; reads as implemented in architecture diagram.

### M3 — `gate_02` profile seed uses invalid placeholder hashes

`hash_a` / `hash_b` are not valid Argon2 strings — fine for RLS test but sloppy; conflates test data with schema constraints.

### M4 — `run_all_gates.py` uses `sys.executable` for Python gates but bash hardcoded

Inconsistent; venv not activated in deployment gate run instructions.

### M5 — `schema/07_roles.sql` grants `sage_migrator` full DML on all tables

Correct for migration, but **no `BYPASSRLS`** — good — yet HANDOFF line 38 says “RLS bypass” which is **wrong terminology** and dangerous for operators.

### M6 — Missing `src/__init__.py` / packaging

No installable package; import path fragility everywhere.

### M7 — jCodeMunch index path conflict

Local index blocked overwriting `/tmp/sage-postgres-fresh` clone — tooling friction for multi-worktree review.

### M8 — No rate limit on `hermes_ingest` / migration scripts

Server rate-limits; bulk tools can hammer DB directly.

### M9 — Feedback stores uncleansed query text

Violates stated PII policy; also no length validation on `notes` beyond Pydantic optional str.

---

## Low Issues

### L1 — Docstring still says “Rate limiting via nginx” while app enforces in-memory limit

### L2 — `SAGE_WORKERS` env read but uvicorn single-process in systemd unit

### L3 — `gate_07` smoke test uses 10 facts, not 100k — misaligned with original perf gate intent

### L4 — `reviews/` directory has 9 review docs with overlapping/contradictory verdicts — no index

### L5 — `credit_card` Luhn check missing (ponytail comment acknowledges regex ceiling)

### L6 — Council transcripts in `reviews/` are megabytes of JSON — repo bloat, unusable without tooling

---

## Documentation Integrity Scorecard (v3.1)

| Document | Grade | Notes |
|:---|:---:|:---|
| `README.md` | **B-** | Honest status section; still says gates “must PASS” without defining live vs skip |
| `docs/DEPLOYMENT.md` | **F** | venv + systemd mismatch — **will not run** |
| `docs/DATA_GOVERNANCE.md` | **C** | Good intent; per-profile policy not implemented |
| `docs/MIGRATION.md` | **B+** | Aligned with code |
| `docs/TECHNICAL_SPECIFICATION.md` | **B** | Improved; PII + attachment paths OK |
| `HANDOFF.md` | **D** | Overclaims council approval; stale HEAD |
| `reviews/council_round7_v3.0_verification.md` | **C+** | Honest “remaining unverified” section ignored by HANDOFF |

---

## Process Auditor: Council Round 7 Autopsy

What happened:

1. Adversarial audit v3.0: **38 issues, REJECT**
2. Phase 0–5 fixes landed (~bed2211..9195ce2)
3. Council given **7 snippets**, not full diff
4. Three models replied **APPROVE** with minimal evidence (32–627 chars)
5. HANDOFF declares victory

This is **not** equivalent to regression testing or deployment verification. Minimum bar for “approved”:

- `run_all_gates.py` with `SAGE_GATES_REQUIRE_LIVE=1` on sage-server VM
- Manual curl of store → search → feedback with PII reject
- `hermes_ingest.py` on sample `state.db`
- systemd service active ≥24h

---

## Fix Plan (Phased)

### Phase A — Make deployment actually work (1 day)

1. Fix `config/sage-mcp.service`: venv uvicorn, `PYTHONPATH=/opt/sage-mcp/src`
2. Update `docs/DEPLOYMENT.md` to match; add post-install smoke: `curl /health`
3. Add CI job: `PYTHONPATH=src python -c "import sage_mcp_server; import pii_guard"`
4. Gate 08: fail if server unreachable when `SAGE_GATES_REQUIRE_LIVE=1`

### Phase B — Complete PII enforcement (2–3 days)

1. Extract `src/sage_guard.py` (or similar) shared by server, ingest, migrate
2. Apply to feedback, ingest, migration text columns
3. Implement `profiles.metadata.pii_policy` override **or** remove from DATA_GOVERNANCE
4. Add `tests/gate_10_pii_reject.py` with false-positive corpus

### Phase C — Honest validation (2 days)

1. `run_all_gates.py --require-live` for production/CI
2. Add gates: attachment FK upload, hermes_ingest smoke, migration live one-row test
3. Remove `|| true` from shellcheck in CI
4. Deploy schema + run gates in GitHub Actions service container

### Phase D — API & data correctness (1–2 days)

1. Fix `score` computation or rename to `similarity` with correct operator
2. Migration dry-run write probe with rollback
3. Embedding import: fail if >N% facts lack embeddings
4. `--create-profile`: generate real keys or remove flag

### Phase E — Documentation & process cleanup (1 day)

1. Fix HANDOFF approval language; update HEAD
2. Mark PRD v1.3 as superseded / not production-ready
3. Add `reviews/README.md` index of verdicts
4. Replace “RLS bypass” with “tenant-scoped migrator writes” everywhere

---

## Re-Audit Acceptance Criteria

- [ ] `systemctl status sage-mcp` active; `curl /health` 200 on deployment VM
- [ ] `SAGE_GATES_REQUIRE_LIVE=1 python3 tests/run_all_gates.py` exits 0 on sage-server
- [ ] PII reject blocks feedback query with email; ingest path guarded
- [ ] Attachment upload to valid message_id succeeds; invalid message_id 404
- [ ] Migration live run + embedding count match on staging SQLite snapshot
- [ ] HANDOFF / council docs do not claim full v3.0 approval without gate evidence

---

## Methodology Notes

- jCodeMunch: `load_index("3s10", "sage-postgres")` at git `9195ce2`; 181 symbols across 31 files
- Re-index of `/home/tristen/projects/sage-postgres-local` blocked by existing index at `/tmp/sage-postgres-fresh` (used indexed content from registered repo)
- Import path failure reproduced: `PYTHONPATH=/opt/sage-mcp python3 -c "import sage_mcp_server"` → ModuleNotFoundError

---

*Reviewers: Ponytail, Pocock, Karpathy, Thermonuclear, Document Skeptic, Process Auditor*  
*Verdict: REJECT — deploy path broken; governance incomplete; gates misleading; process overclaims approval*
