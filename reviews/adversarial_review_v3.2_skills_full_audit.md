# SAGE v2.0 — Adversarial Code & Document Audit v3.2 (Skills-Guided)

**Date:** 2026-06-28  
**Repo:** `3s10/sage-postgres` @ `1df4de9`  
**Scope:** Full codebase — original git history **and** Phase 0–5 agent fixes (`bed2211`..`1df4de9`)  
**Method:** Multi-skill adversarial review (see §Methodology)  
**Prior art:** `adversarial_review_v3.0_full_audit.md`, `adversarial_review_v3.1_post_fix_audit.md`, `council_round7_v3.0_verification.md`

---

## Executive Summary

| Severity | Count | Change vs v3.1 |
|:---|:---:|:---|
| **Critical** | 5 | +1 (new: message list duplication) |
| **High** | 12 | +2 |
| **Medium** | 11 | +2 |
| **Low** | 8 | +2 |

**Verdict: REJECT for production.**

Phase 0–5 fixed real v3.0 blockers in *source*, but the system still **cannot be deployed by following its own docs**, **PII governance is half-wired**, **validation gates certify nothing**, and **LLM Council process produced false confidence**. This review documents *why* each finding exists and *who* (original code, agent fix, council doc) is responsible — so the Council can see exactly where it went wrong.

---

## Methodology — Three Skill Sets Applied

This audit explicitly applies the installed skill libraries:

### 1. addyosmani/agent-skills

| Skill | Application |
|:---|:---|
| **code-review-and-quality** | Five-axis review: Correctness, Readability, Architecture, Security, Performance (§2) |
| **security-and-hardening** | STRIDE threat model at trust boundaries; OWASP patterns (§2.4, §5) |
| **test-driven-development** | Gates evaluated as proof infrastructure — skip-as-pass is anti-TDD (§C3) |
| **documentation-and-adrs** | Doc integrity scorecard; claims vs code (§6) |
| **incremental-implementation** | Phase 0–5 assessed as slices — which slices were verified vs assumed (§7) |

### 2. mattpocock/skills

| Skill | Application |
|:---|:---|
| **review** | Two-axis separation: **Standards** (how code should be written) vs **Spec** (what PRD/docs require) — reported separately in §3 |
| **triage** | Severity assignment; ship-blocking vs hygiene |
| **diagnosing-bugs** | Repro steps for deployment failure, import path, gate theater |

### 3. DietrichGebert/ponytail

| Skill | Application |
|:---|:---|
| **ponytail-audit** | Whole-repo complexity hunt — ranked deletion list (§4) |
| **ponytail-review** | Phase 0–5 diff (`bf625af...HEAD`) complexity pass (§4.2) |
| **ponytail** (rule) | Minimum runnable checks; no framework bloat |

**Evidence collection:**

- Read full `src/*.py`, schema, tests, CI, deployment docs
- Reproduced: `PYTHONPATH=/opt/sage-mcp python3 -c "import sage_mcp_server"` → `ModuleNotFoundError`
- Ran: `python3 tests/run_all_gates.py` → `ALL GATES PASSED (or skipped)` with zero live services

---

## §1 — Issue Register (All Findings)

### Critical (Ship-Blocking)

#### C1 — systemd unit cannot start the server

| Field | Value |
|:---|:---|
| **Files** | `config/sage-mcp.service`, `docs/DEPLOYMENT.md` §6 |
| **Introduced by** | Original git (`config/sage-mcp.service` predates Phase 0–5); **not fixed** in agent pass |
| **Skill axis** | Correctness, Spec fail |

```ini
WorkingDirectory=/opt/sage-mcp
Environment=PYTHONPATH=/opt/sage-mcp
ExecStart=/usr/bin/python3 -m uvicorn sage_mcp_server:app ...
```

**Problems:**

1. Modules live in `src/` — `PYTHONPATH=/opt/sage-mcp` → import failure.
2. DEPLOYMENT §6 creates `.venv` and installs deps; systemd uses system Python without venv.
3. `pii_guard` is a sibling import under `src/` — same failure.

**Why this matters:** Official deployment path produces a crash-looping service. Gates 03/08 skip when server unreachable — masking entirely.

**Fix (with reason):**

```ini
WorkingDirectory=/opt/sage-mcp/src
Environment=PYTHONPATH=/opt/sage-mcp/src
ExecStart=/opt/sage-mcp/.venv/bin/uvicorn sage_mcp_server:app --host 127.0.0.1 --port 8744
```

*Reason:* Align runtime with directory layout and venv created in DEPLOYMENT.md. Without this, every downstream gate and council “APPROVE” is theoretical.

---

#### C2 — PII governance is documentation theater

| Field | Value |
|:---|:---|
| **Files** | `src/pii_guard.py`, `src/sage_mcp_server.py`, `src/hermes_ingest.py`, `src/sage_migrate.py`, `docs/DATA_GOVERNANCE.md` |
| **Introduced by** | Agent added `pii_guard.py` + partial wiring (9195ce2); **incomplete** |
| **Skill axis** | Security (Information Disclosure), Spec fail |

| Persist path | PII guarded? |
|:---|:---:|
| `memory/store`, `batch_store` | ✅ |
| `append_message` content/reasoning | ✅ |
| **`memory/feedback`** query/expected/actual/notes | ❌ |
| **`hermes_ingest.py`** all text | ❌ |
| **`sage_migrate.py`** all migrated text | ❌ |
| Per-profile `metadata.pii_policy` | ❌ documented, not implemented |

**Why Council went wrong:** Round 7 verified 7 snippets; PII was in “remaining unverified” (H1–H11) but HANDOFF and Round 7 synthesis imply broader closure. DATA_GOVERNANCE was written *after* partial implementation — doc ahead of code.

**Fix (with reason):**

1. Move `guard_sensitive_text()` to `src/sage_guard.py` (shared, stdlib-only policy loader).
2. Call from feedback, ingest, migrate on every text column.
3. Either implement `profiles.metadata.pii_policy` override **or** delete that claim from DATA_GOVERNANCE.

*Reason:* Threat model in DATA_GOVERNANCE §Threat Model names episodic + semantic PII as primary risks. Guarding only 3 of 6 persist paths leaves the documented attack surface open.

---

#### C3 — Validation gates certify nothing

| Field | Value |
|:---|:---|
| **Files** | `tests/run_all_gates.py`, all `tests/gate_*` |
| **Introduced by** | Original gate design; agent renumbered but preserved skip-as-pass |
| **Skill axis** | TDD / Process |

| Problem | Example |
|:---|:---|
| Skip → exit 0 | Gate 01: no asyncpg → SKIP → success |
| No server → skip | Gate 08: connection refused → SKIP |
| No `--require-live` | Banner: “ALL GATES PASSED (or skipped)” |
| Missing coverage | No gate for ingest, attachments, PII, live migration |

**Repro (this audit):** Ran `python3 tests/run_all_gates.py` on dev machine — all gates skipped or passed; exit 0.

**Why Council went wrong:** Round 7 listed “run gates against live PostgreSQL” as acceptance criteria but still issued APPROVE before anyone ran them. Council treated *existence* of tests as *evidence*.

**Fix (with reason):**

1. Add `SAGE_GATES_REQUIRE_LIVE=1` — any SKIP → exit 1.
2. Add gates 10–12: PII reject, attachment FK, hermes_ingest smoke.
3. CI: deploy schema in service container + run gates with `--require-live`.

*Reason:* README and DEPLOYMENT §9 say gates “must PASS before production.” Skip-as-pass makes that statement false.

---

#### C4 — Council / HANDOFF misrepresent approval scope

| Field | Value |
|:---|:---|
| **Files** | `HANDOFF.md`, `reviews/council_round7_v3.0_verification.md` |
| **Introduced by** | Council process + agent HANDOFF doc |
| **Skill axis** | Process / Spec |

**Timeline:**

1. v3.0 audit: 38 issues, REJECT
2. Phase 0–5 fixes land (~bed2211..9195ce2)
3. Council given **7 inline snippets**, not full diff
4. glm-5.2: 627 chars of evidence; kimi/qwen: **32–33 char rubber stamps**
5. HANDOFF: “Council Round 7 unanimous approval” at HEAD `3eac972` (stale vs `1df4de9`)

**Council false claims vs code:**

| Council claim (Round 7) | Actual code state |
|:---|:---|
| H4: “similarity 0 occurrences, distance 9” | `score = 1.0 - dist` still present at `sage_mcp_server.py:227,672` — misleading derived field |
| C1 verified | `set_config` fixed, but **systemd still broken** — deploy untested |
| “all v3.0 fixes verified” | 7 of 38 sampled; C2,C5,C6,C8,H1–H11 explicitly unverified |

**Fix (with reason):**

1. HANDOFF: change to “7-fix sample verified; full closure requires v3.2 acceptance criteria.”
2. Council protocol: require gate output attachment before APPROVE.
3. Ban APPROVE responses under 200 chars without file:line evidence.

*Reason:* Organizational false confidence causes production incidents. This is the highest-leverage process fix.

---

#### C5 — `get_messages` duplicates rows when attachments exist *(NEW in v3.2)*

| Field | Value |
|:---|:---|
| **File** | `src/sage_mcp_server.py:757–767` |
| **Introduced by** | Original LEFT JOIN pattern; **not fixed** in Phase 0–5 |
| **Skill axis** | Correctness |

```sql
FROM messages m
LEFT JOIN message_attachments ma ON m.id = ma.message_id
```

No `DISTINCT`, no aggregation — a message with 3 attachments returns **3 identical message rows**. Pagination counts are wrong; clients may double-process messages.

**Fix (with reason):** Remove attachment columns from list endpoint (attachments have dedicated route) **or** use subquery/json aggregation.

*Reason:* API contract implies one row per message. LEFT JOIN without GROUP BY violates that invariant.

---

### High

#### H1 — `score = 1.0 - distance` is mathematically wrong

| Field | Value |
|:---|:---|
| **File** | `src/sage_mcp_server.py:221–230, 672` |
| **Introduced by** | Agent “fix” for H4 (renamed similarity→distance) but kept bogus score |
| **Council error** | Round 7 marked H4 ✅ based on grep for “similarity” string — did not validate score semantics |

pgvector cosine distance ∈ [0, 2] for normalized vectors. `score` can be **negative**. Clients using score for thresholds will mis-rank.

**Fix:** Drop `score` field **or** `score = max(0.0, 1.0 - distance)` with documented operator semantics.

*Reason:* Returning a field named `score` implies [0,1] similarity; current math lies to callers.

---

#### H2 — `--create-profile` inserts fake credentials

| Field | Value |
|:---|:---|
| **File** | `src/sage_migrate.py:162–163` |
| **Introduced by** | Agent Phase 1 |

Placeholder `pending_prefix__` and invalid Argon2 hash. Profile exists but is unusable; operators may forget before cutover.

**Fix:** Generate real prefix+hash via same script as DEPLOYMENT §5, or fail without `--also-generate-key`.

---

#### H3 — Migration dry-run never probes RLS writes

| Field | Value |
|:---|:---|
| **File** | `src/sage_migrate.py:422–425` |
| **Introduced by** | Original; agent added tenant_transaction but dry-run skips it |

Dry-run prints checksums without opening a write transaction. Wrong DSN role / missing grants only fail on live run.

**Fix:** Dry-run mode: BEGIN → insert one row → ROLLBACK per store.

---

#### H4 — PII regex false positives

| Field | Value |
|:---|:---|
| **File** | `src/pii_guard.py:22–37` |
| **Introduced by** | Agent (9195ce2) |

`credit_card` matches any 13–19 digit run; `ipv4` matches version strings. Default `reject` blocks legitimate memory.

**Fix:** Narrow patterns; Luhn for PAN; false-positive corpus in gate 10.

---

#### H5 — CI does not enforce quality

| Field | Value |
|:---|:---|
| **File** | `.github/workflows/ci.yml:22` |

`shellcheck ... || true` never fails. No import test with `PYTHONPATH=src`. No gate run.

**Fix:** Remove `|| true`; add compile+import job; add postgres service + gates.

---

#### H6 — `hermes_ingest` bypasses PII layer

| Field | Value |
|:---|:---|
| **File** | `src/hermes_ingest.py` (all ingest paths) |

Bulk path writes directly to PostgreSQL. Server PII reject is bypassed entirely.

---

#### H7 — Embedding migration: silent partial import

| Field | Value |
|:---|:---|
| **File** | `src/sage_migrate.py:480–483` |

Missing `.npy` → skip, no aggregate failure unless manual count check at end.

---

#### H8 — Attachment upload: no MIME allowlist / quota per tenant

| Field | Value |
|:---|:---|
| **File** | `src/sage_mcp_server.py:826–869` |

10MB × unbounded uploads = DoS. Arbitrary BYTEA storage.

---

#### H9 — API key prefix enumeration surface

| Field | Value |
|:---|:---|
| **File** | `schema/07_roles.sql:40–46`, `sage_mcp_server.py:287–293` |

16-char prefix better than 8, but prefix-miss vs hash-fail may differ in timing. Doc at line 272 still says “first 8 chars.”

---

#### H10 — PRD v1.3 still “Production-Ready”

| Field | Value |
|:---|:---|
| **File** | `docs/PRD-v1.3.md:6` |

Contradicts README/ROADMAP. Council validated PRD v2.7 but v1.3 header never updated.

---

#### H11 — `hermes_ingest` N+1 in batch insert *(NEW)*

| Field | Value |
|:---|:---|
| **File** | `src/hermes_ingest.py:299–318` |

After `executemany` for facts, loops each row: `fetchval` + `execute` for embedding. 500 facts = 1000 extra queries per batch.

**Fix:** Single INSERT…SELECT from unnest, or RETURNING clause on fact upsert.

---

#### H12 — Gate 06 does not validate dry-run success semantics *(NEW)*

| Field | Value |
|:---|:---|
| **File** | `tests/gate_06_migration_dryrun.sh` |

Exits 0 if SAGE_DIR missing (SKIP). Does not check profile exists, DSN connects, or migrator role works. `set -e` only helps if Python exits non-zero — dry-run never fails on RLS.

---

### Medium (selected)

| ID | Issue | Introduced by | Fix reason |
|:---|:---|:---|:---|
| M1 | HANDOFF HEAD stale (`3eac972` vs `1df4de9`) | Agent | Session docs must match git or mislead next operator |
| M2 | DATA_GOVERNANCE promises IP allowlist “(future)” without tracker | Agent doc | Reads as implemented in architecture diagram |
| M3 | `gate_02` seeds invalid Argon2 placeholders | Agent gate rewrite | Sloppy test data; conflates with schema constraints |
| M4 | `tenant_transaction` duplicated 3× (server, migrate, ingest) | Original + agent | Drift risk; one bug fixed in one copy only |
| M5 | HANDOFF “RLS bypass” terminology | Council/agent HANDOFF | `sage_migrator` uses tenant-scoped writes, not BYPASSRLS — dangerous operator confusion |
| M6 | No `src/__init__.py` / packaging | Original | Import fragility; no `pip install -e .` |
| M7 | `authenticate()` doc says 8-char prefix, code uses 16 | Original doc drift | Operators generate wrong keys |
| M8 | In-memory rate limit not shared across workers | Agent | SAGE_WORKERS=2 in DEPLOYMENT but limit is per-process |
| M9 | Feedback stores uncleansed query text | Original endpoint; agent didn't wire PII | Violates DATA_GOVERNANCE |
| M10 | TECHNICAL_SPEC “RLS bypass detected” troubleshooting | Original | Wrong mental model for operators |
| M11 | `_insert_facts_batch` re-fetches fact_id after upsert | Agent ingest | Could use RETURNING or known UUID |

### Low (selected)

| ID | Issue |
|:---|:---|
| L1 | Module docstring: “Rate limiting via nginx” — app enforces in-memory |
| L2 | `SAGE_WORKERS` env unused by systemd unit (single uvicorn) |
| L3 | `gate_07` uses 10 facts not 100k — perf gate intent diluted |
| L4 | 10+ review docs with contradictory verdicts — no `reviews/README.md` index |
| L5 | Council JSON transcripts in repo — megabytes, unusable without tooling |
| L6 | `sqlite_dict`/`row_get` duplicated in migrate + ingest |
| L7 | `SectionParser` class with one static method — could be function |
| L8 | `EmbeddingGenerator` wraps one `encode()` call — inline unless reused |

---

## §2 — Five-Axis Review (addyosmani/code-review-and-quality)

### 2.1 Correctness — **FAIL**

- Deploy path broken (C1)
- PII incomplete (C2)
- Message list duplication (C5)
- Score math wrong (H1)
- Dry-run false confidence (H3)

### 2.2 Readability & Simplicity — **MIXED**

**Good:** `set_config(..., true)` comment cites Council Round 13; `sqlite_dict()` fix is clear; Pydantic models readable.

**Bad:** 870-line monolith `sage_mcp_server.py`; duplicated transaction helpers; stale docstrings (8 vs 16 char prefix).

### 2.3 Architecture — **MIXED**

**Good:** RLS + SECURITY DEFINER `verify_api_key`; composite FKs; migrator role separate from app role.

**Bad:** PII policy not centralized; ingest/migrate bypass server layer; no package boundary (`src/` flat imports).

### 2.4 Security — **FAIL**

STRIDE at HTTP boundary:

| Threat | Status |
|:---|:---|
| Spoofing | Argon2id ✅; prefix timing ⚠️ |
| Tampering | Parameterized SQL ✅ |
| Information disclosure | PII gaps ❌; feedback unguarded ❌ |
| Denial of service | Rate limit per-process ⚠️; attachment unbounded ⚠️ |
| Elevation | RLS enforced ✅ |

### 2.5 Performance — **MIXED**

HNSW index present ✅. Ingest N+1 ❌. Batch store loops sequentially in one transaction (OK for correctness, slow at scale).

---

## §3 — Standards vs Spec (mattpocock/review)

### Standards — **FAIL**

| Standard source | Violation |
|:---|:---|
| DEPLOYMENT.md layout | systemd ≠ venv/PYTHONPATH instructions |
| TECHNICAL_SPEC API | Message list may duplicate; score semantics undocumented |
| Project ponytail rule | Duplicated helpers; missing shared guard module |
| HANDOFF accuracy | Stale HEAD; overclaimed approval |

### Spec — **FAIL**

| Spec source | Requirement | Status |
|:---|:---|:---|
| PRD v1.3 §18 Gates | Gates must pass on deployment server | Skip-as-pass ❌ |
| DATA_GOVERNANCE | Server-side PII on all persist paths | Partial ❌ |
| ROADMAP P0 | PII governance | Partial ❌ |
| MIGRATION.md | CLI flags | Aligned ✅ |
| README | Not production-ready until gates pass | True statement, false achievable state ❌ |

**Summary:** Standards fail: 8 findings. Spec fail: 5 requirements missing or partial. Worst Standards issue: deployment systemd. Worst Spec issue: PII on all paths.

---

## §4 — Ponytail Complexity Audit

### 4.1 Whole-repo ranked cuts

```
yagni tenant_transaction x3 in server/migrate/ingest. One sage_db.py module. [src/]
yagni SectionParser class, one staticmethod. Def parse_sections(text). [hermes_ingest.py]
yagni EmbeddingGenerator class wrapping one encode(). Inline in ingest_memory_md. [hermes_ingest.py]
shrink sqlite_row + row_get duplicated. Import sage_sqlite helpers once. [migrate + ingest]
shrink _insert_facts_batch per-row fetchval loop. RETURNING id from upsert. [hermes_ingest.py:299-318]
delete reviews/council_round*.md megabyte JSON blobs from git; link externally. [reviews/]
stdlib hand-rolled advisory lock hash fine; keep. [sage_migrate.py]
```

**net: ~120 lines, 0 deps removable.**

Lean parts worth keeping: `pii_guard.py` stdlib-only; `verify_schema.sql`; gate helpers.

### 4.2 Phase 0–5 diff review (bf625af...HEAD)

```
sage_mcp_server.py:L221-230: yagni score field duplicates distance with wrong math. Drop score or fix; clients use distance.
sage_migrate.py:L80-86: shrink sqlite_row + row_get. One sqlite_dict(row).get(k, d) inline.
tests/run_all_gates.py:L41: delete "or skipped" success banner. Fail closed when require-live.
config/sage-mcp.service:L10-12: delete wrong PYTHONPATH. /opt/sage-mcp/src (not added in diff — still broken).
HANDOFF.md:L38: delete "RLS bypass" phrase. "tenant-scoped migrator writes".
```

---

## §5 — Council Accountability Matrix

*Where the LLM Council went wrong — with evidence and required corrections.*

| # | Council action | What went wrong | Evidence | Required change |
|:---|:---|:---|:---|:---|
| 1 | Round 7 APPROVE “all v3.0 fixes” | Verified 7/38 snippets only | `council_round7_v3.0_verification.md:60-68` lists unverified items; synthesis ignores them | APPROVE only after full gate log attached |
| 2 | Round 7 H4 ✅ | Grep for string “similarity” ≠ correct API semantics | `score = 1.0 - dist` still at server L227 | Validate response *shape and math*, not keyword absence |
| 3 | kimi/qwen 32-char APPROVE | Rubber-stamp without reading | Round 7 responses: 32–33 chars | Reject sub-200-char APPROVE without file:line |
| 4 | HANDOFF “unanimous approval” | Implies full ship sign-off | HANDOFF.md:5,29 vs Round 7 remaining list | Reword: “7-fix sample verified” |
| 5 | HANDOFF “RLS bypass” | Wrong security terminology | HANDOFF.md:38; schema has no BYPASSRLS | “Tenant-scoped migrator writes via set_config” |
| 6 | PRD v2.7 approved | v1.3 header still “Production-Ready” | PRD-v1.3.md:6 | Supersede v1.3 or update status |
| 7 | Round 5 “C1 server cannot import” | Partially fixed in source, never in systemd | Import fails with documented PYTHONPATH | Council should require deploy smoke, not source grep |
| 8 | Phase 0–5 not re-reviewed | Agent fixes introduced new gaps (PII partial, fake profile) | pii_guard only on 3 paths | Full diff review mandatory after agent pass |
| 9 | Gates accepted as proof | Existence ≠ execution | `run_all_gates.py` output this audit | `--require-live` before any APPROVE |
| 10 | DATA_GOVERNANCE written | Doc ahead of implementation | Per-profile policy missing | Spec-first: implement then document |

---

## §6 — Attribution: Original Git vs Agent Fixes vs Council Docs

### Original git code (pre-bed2211) — still broken or unfixed

- systemd PYTHONPATH / venv mismatch
- Gate skip-as-pass design
- `get_messages` LEFT JOIN duplication
- PRD v1.3 production-ready header
- Monolithic server structure
- Feedback endpoint without PII

### Agent Phase 0–5 fixes — real improvements, incomplete

| Fix | Good | Still wrong |
|:---|:---|:---|
| `set_config(..., true)` | ✅ Correct RLS context | — |
| `sqlite_dict()` | ✅ Fixes crash | Duplicated helper |
| Attachment route + message_id | ✅ FK enforced | — |
| `.npy` embedding migration | ✅ Implemented | Silent skip on missing |
| `pii_guard.py` | ✅ Stdlib module | Not wired everywhere |
| Gate renumbering | ✅ Clearer order | Still skip-as-pass |
| `verify_schema.sql` | ✅ Exists | CI doesn't run full gates |
| distance + score fields | ⚠️ Partial H4 fix | score math wrong |

### Council / process artifacts — actively harmful

- False closure after 7-snippet sample
- HANDOFF overclaim
- Rubber-stamp APPROVE responses
- “RLS bypass” misinformation

---

## §7 — Fix Plan With Reasons (for Council re-run)

### Phase A — Make deployment work (1 day)

| # | Change | Reason |
|:---|:---|:---|
| A1 | Fix `config/sage-mcp.service` venv + PYTHONPATH | C1: documented path must start server |
| A2 | DEPLOYMENT §6 post-install curl smoke | Prove systemd actually works |
| A3 | CI: `PYTHONPATH=src python -c "import sage_mcp_server"` | Catch import regressions |
| A4 | Gate 08 fail when unreachable + require-live | C3: stop false PASS |

### Phase B — Complete PII (2–3 days)

| # | Change | Reason |
|:---|:---|:---|
| B1 | Shared `sage_guard.py` | Single policy module — DATA_GOVERNANCE threat model |
| B2 | Guard feedback, ingest, migrate | C2: all persist paths |
| B3 | Profile metadata override or doc deletion | Spec/code alignment |
| B4 | Gate 10 false-positive corpus | Prove reject mode usable |

### Phase C — Honest validation (2 days)

| # | Change | Reason |
|:---|:---|:---|
| C1 | `--require-live` flag | README/DEPLOYMENT claim becomes true |
| C2 | Gates 10–12 | Cover ingest, attachment, PII |
| C3 | CI shellcheck without `\|\| true` | H5 |
| C4 | GitHub Actions postgres + gates | End-to-end proof |

### Phase D — API correctness (1–2 days)

| # | Change | Reason |
|:---|:---|:---|
| D1 | Fix or remove `score` | H1: don't lie to clients |
| D2 | Fix get_messages JOIN | C5: one row per message |
| D3 | Migration dry-run write probe | H3 |
| D4 | Embedding import failure threshold | H7 |
| D5 | `--create-profile` real keys | H2 |

### Phase E — Process & docs (1 day)

| # | Change | Reason |
|:---|:---|:---|
| E1 | HANDOFF approval language | C4: stop false confidence |
| E2 | PRD v1.3 superseded banner | H10 |
| E3 | `reviews/README.md` index | L4 |
| E4 | Council protocol: no APPROVE without gate log | §5 accountability |
| E5 | Fix authenticate docstring 8→16 | M7 |

---

## §8 — Re-Audit Acceptance Criteria

- [ ] `systemctl status sage-mcp` active; `curl /health` 200 on deployment VM
- [ ] `SAGE_GATES_REQUIRE_LIVE=1 python3 tests/run_all_gates.py` exits 0 on sage-server
- [ ] PII reject blocks feedback query with email; ingest + migrate guarded
- [ ] Attachment upload valid message_id succeeds; invalid 404
- [ ] get_messages returns one row per message with multiple attachments
- [ ] Migration live run + embedding count match on staging SQLite
- [ ] HANDOFF / council docs do not claim full approval without gate evidence
- [ ] Council Round N includes attached gate log, not snippet-only APPROVE

---

## §9 — Documentation Integrity Scorecard (v3.2)

| Document | Grade | Notes |
|:---|:---:|:---|
| `README.md` | B- | Honest status; gates undefined for skip |
| `docs/DEPLOYMENT.md` | **F** | venv + systemd mismatch |
| `docs/DATA_GOVERNANCE.md` | C | Intent good; implementation partial |
| `docs/MIGRATION.md` | B+ | Aligned with code |
| `docs/TECHNICAL_SPECIFICATION.md` | B- | Improved; score semantics missing |
| `docs/PRD-v1.3.md` | **F** | “Production-Ready” false |
| `HANDOFF.md` | **D** | Overclaims; stale HEAD |
| `reviews/council_round7_v3.0_verification.md` | C+ | Honest remaining list; ignored by synthesis |

---

## §10 — Methodology Notes

- Skills applied from `~/.cursor/skills/` (addyosmani, mattpocock, ponytail sets)
- Full read of `src/sage_mcp_server.py`, `sage_migrate.py`, `hermes_ingest.py`, `pii_guard.py`
- Schema RLS policies verified in `schema/03_semantic.sql`, `07_roles.sql`
- Import repro: `PYTHONPATH=/opt/sage-mcp` → ModuleNotFoundError (matches DEPLOYMENT layout)
- Gates run: all skipped/passed, exit 0 — confirms C3

---

**Reviewers (skill personas):**  
- Ponytail (complexity) — ponytail-audit, ponytail-review  
- Pocock (standards/spec) — review, triage  
- addyosmani axes — code-review-and-quality, security-and-hardening  
- Process Auditor — council accountability  

**Verdict: REJECT** — deploy path broken; governance incomplete; gates misleading; council process produced false confidence. Phase A–E required before re-submit to Council.
