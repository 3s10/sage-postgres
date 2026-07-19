# NapMem Adversarial Review

**Date:** 2026-07-19  
**Repo:** `3s10/sage-postgres` @ `bc3c2d5`  
**Scope:** NapMem-lite Phases 0–4 (code, schema, CI, ops docs)  
**Method:** Fresh clone + jCodemunch/jDocMunch index, code-path tracing, pytest inventory, deployment-script audit, parallel code-review + security-auditor passes  
**Verdict:** **REQUEST CHANGES** — Phases 1–4 are largely code-complete and locally tested (~93 NapMem-related tests), but **three blockers** prevent safe fleet rollout of the worker and episodic path, and **CI does not yet enforce NapMem schema or integration tests**.

> **RESOLUTION (2026-07-19, same day):** every finding below is fixed, merged, and
> deployed — PRs #14, #17, #19, #20 (né #15), #21 (né #16), #22 (né #18); issues
> #8–#13 closed; CI green as of `1374cfd`. Three further bugs surfaced and were
> fixed during remediation (TTL sentinel `09738bf`, lint tenancy model `1374cfd`,
> self-updating deploy script `eb4f796`). Outcome log: `results.md` §"Remediation
> complete". This document is preserved as the point-in-time review of `bc3c2d5`.

---

## Executive summary

The project has moved fast: hybrid search, dual-write episodic sync, consolidation worker, profile doc, topic tracks, and opt-in navigation tools all exist in `main`. Phase 0 baseline is captured (`baseline.md`, n=34 golden set, hit@5=0.53). Production host has Steps 1–2 deployed per `RUNBOOK.md`; worker (Step 4) is correctly gated on an extraction spike.

Adversarial review found **3 critical**, **9 important**, and several documentation/CI gaps. None are architectural show-stoppers, but **C1–C3 must be fixed before enabling the consolidation worker fleet-wide** or trusting episodic session scoping.

| Area | Assessment |
|---|---|
| Retrieval (Phase 1) | Implemented; baseline shows expected FTS/threshold gaps partially addressed |
| Episodic dual-write (2a) | Works but **session identity is broken** (C3) — duplicates and weak recency |
| Worker (2b) | Logic sound; **will not start** under default `SAGE_DSN` (C2); reconcile edge case (I4) |
| Upper pyramid (3) | Implemented; profile counter reset bug (I5) |
| Tools (4) | Shipped dark; **2-call cap not enforced** (I3); prompt says 4 |
| CI / fresh install | **NapMem migrations not in standard deploy** (C1); NapMem tests not in CI (I8) |
| Security | No criticals; 2 highs (rate-limit IP, worker role) — see `SECURITY_REVIEW.md` |

**Recommended next action:** Execute `FIX_PLAN.md` items **F-C1 → F-C3** before Step 4 (worker) in `RUNBOOK.md`. Re-run Phase 0 harness after fixes.

---

## Critical findings (block rollout)

### C1 — NapMem schema absent from standard deploy and CI gate

**Evidence:** `schema/deploy_schema.sh` stops at `08_retention.sql`. Migrations `09_fts.sql`, `10_records.sql`, `11_tracks.sql` are applied only by `scripts/deploy_sage_host.sh` (production hot path), not fresh installs or CI.

**Impact:** `tests/gate_01_schema_verify.py` `REQUIRED_TABLES` omits `consolidation_state`, `topic_tracks`, and NapMem columns. CI Postgres never validates NapMem DDL. A developer following README “`bash schema/deploy_schema.sh`” gets a server that crashes on `facts.status` or hybrid search.

**Severity:** Critical for reproducibility and CI truthfulness.

---

### C2 — Worker cannot enumerate profiles under default `SAGE_DSN`

**Evidence:** `sage_consolidate.run_cycle` executes `SELECT id FROM profiles` (`sage_consolidate.py:596`). `schema/07_roles.sql` revokes `SELECT ON profiles FROM sage_app`. Worker docstring says it uses the app role with per-profile RLS.

**Impact:** Worker exits empty or errors on startup when `SAGE_DSN` is the normal agent/app credential — the documented default.

**Severity:** Critical — Step 4 of `RUNBOOK.md` cannot succeed without a non-standard DSN or role change.

---

### C3 — No conversation ensure; `hermes_session_id` never set on live path

**Evidence:**

- Client `_ensure_conversation` calls `POST /api/v1/conversations` with `hermes_session_id` only inside `metadata`, not the column (`client/hermes/memory_provider/__init__.py:295–299`).
- Server `create_conversation` inserts `(id, profile_id, title, source, metadata)` only — **no `hermes_session_id` column** (`sage_mcp_server.py:1161–1166`).
- Schema defines `UNIQUE(hermes_session_id, profile_id)` (`04_episodic.sql`) but NULLs do not dedupe — **every agent restart creates a new conversation** for the same Hermes session.
- No `POST /conversations/ensure` endpoint exists (jCodemunch: zero matches).

**Impact:** Episodic recency in prefetch (`conversation_id` scoping) fragments across duplicate conversations. Worker checkpoint still advances, but provenance and “last turn” retrieval attach to the wrong thread. Ingest/migrate paths correctly set the column; live Hermes path does not.

**Severity:** Critical for Phase 1 Task 1.3 and Phase 2 provenance story.

---

## Important findings (fix before Phase 5 sign-off)

### I1 — Checkpoint is timestamp-only, not `(created_at, message_id)`

Worker advances `last_message_created_at = max(batch.created_at)` (`sage_consolidate.py:576`). Messages sharing the same timestamp (bulk import, clock skew) can be skipped or reprocessed. Spec in phase docs implied message-id cursor for exactly-once semantics.

**Risk:** Medium — duplicate extraction reconciled to `skip` (safe) or missed turns (bad).

---

### I2 — Reconcile `skip` without valid `target_id` stores a duplicate

**Evidence:** `reconcile_record` returns `"skipped"` only when `action == "skip" and target` (`sage_consolidate.py:293–294`). If LLM says `skip` but omits/wrong `target_id`, code falls through to `_store_record` → duplicate active facts.

**Risk:** Medium — undermines dedup goal of Phase 2b.

---

### I3 — Phase 4 tool cap: spec says 2, code says 4, no enforcement

**Evidence:**

- `phase4_navigation.md` Task 4.2: hard cap **2** calls/turn in dispatch.
- `system_prompt_block` says “at most **4** memory tool calls” (`__init__.py:210`).
- `handle_tool_call` has **no per-turn counter** — unlimited calls if the model ignores the prompt.

**Risk:** Medium — untrained models can spam tools (paper: 48.4 vs 54.1).

---

### I4 — Profile-doc refresh counter resets even when LLM fails

**Evidence:** `_maybe_update_upper_layers` zeroes `records_since_profile_update` after calling `refresh_profile_doc` regardless of success (`sage_consolidate.py:523–530`). `refresh_profile_doc` returns early on `LlmError` without raising.

**Risk:** Low–medium — profile doc updates stall silently until another  threshold worth of records accumulates.

---

### I5 — `_conversation_id` not reset on new Hermes session

**Evidence:** `initialize()` sets config but does not clear `_conversation_id` (`__init__.py:195–198`). If the provider instance is reused across sessions, episodic sync attaches to the prior session’s conversation.

**Risk:** Medium — depends on Hermes lifecycle; defensive reset is cheap.

---

### I6 — `memory_retrieve` omits `status` and `superseded_by`

**Evidence:** Response fields stop at `created_at` (`sage_mcp_server.py:1008–1016`). Reconciled/superseded facts look active to tool consumers.

**Risk:** Low–medium — navigation tools may cite stale records.

---

### I7 — NapMem tests excluded from CI workflow

**Evidence:** `.github/workflows/ci.yml` security pytest list omits `test_hybrid_search`, `test_consolidate_unit`, `test_sync_turn`, `test_tools_and_profile`, `test_prefetch_budget`, `test_stats_endpoint`, `test_sage_llm`. These pass locally (~93) but regressions won’t block merge.

**Risk:** Medium — high churn areas unguarded.

---

### I8 — `gate_01` / `verify_schema.sql` do not cover NapMem objects

Related to C1. Even after manual migration on production, CI green does not prove NapMem schema health.

---

### I9 — Extraction spike still pending (operational, not a code defect)

`RUNBOOK.md` correctly gates Step 4 on human quality review. Until spike passes, 2b/3 remain inactive despite code-complete status.

---

## Documentation findings

| ID | Issue | Location |
|---|---|---|
| D1 | PRD header still `@ 9f78ed1`, “Draft for review” | `PRD.md` |
| D2 | Success metrics table still “TBD in Phase 0” | `PRD.md` §4 |
| D3 | RUNBOOK commit reference stale (`60d9d4c` vs `bc3c2d5`) | `RUNBOOK.md` |
| D4 | README omits NapMem doc map | `README.md` |
| D5 | Phase 4 doc requires 2-call cap; implementation diverges | `phase4_navigation.md` vs code |

`baseline.md` was reconciled (n=34 golden set, storage captured via SSH) — earlier “internal contradiction” notes from mid-session are **resolved**.

---

## Positive observations

1. **Security baseline is strong:** RLS tested in gates, PII guard, tenant HTTP isolation, SQL parameterization, tools dark by default.
2. **Dual-write design** avoids retrieval cliff — correct sequencing in PLAN/RUNBOOK.
3. **Reconciliation is reversible** — `superseded_by` + status filter; no hard deletes.
4. **Phase 0 harness** is reusable for Phase 5 regression (`bench_memory.py`, `eval_retrieval.py`, contract verifier).
5. **Worker crash safety** — checkpoint in same transaction as writes; advisory lock per profile.
6. **`/api/v1/stats`** honestly labels DB size as database-wide.
7. **Production deploy script** (`deploy_sage_host.sh`) applies NapMem migrations idempotently before restart — correct order.

---

## Verdict matrix

| Gate | Pass? |
|---|---|
| Phase 0 baseline captured | ✅ |
| Phase 1 code complete | ✅ |
| Phase 2a deployed | ✅ (with C3 caveat) |
| Phase 2b worker runnable | ❌ C2 (+ C3 degrades quality) |
| Phase 3 endpoints + schema | ✅ on prod host |
| Phase 4 ships dark | ✅ (I3 before `SAGE_TOOL_TIER=full`) |
| CI enforces NapMem | ❌ C1, I7, I8 |
| Security review | ⚠️ 2 High — see `SECURITY_REVIEW.md` |
| Ready for Step 4 spike + worker | ❌ Fix C1–C3 first |

---

## Related documents

| File | Purpose |
|---|---|
| [`JUNIOR_DEV_FULL_GUIDE.md`](JUNIOR_DEV_FULL_GUIDE.md) | **Primary handoff for implementers** |
| [`FIX_PLAN.md`](FIX_PLAN.md) | Per-issue verify → fix → done → test |
| [`SECURITY_REVIEW.md`](SECURITY_REVIEW.md) | Threat-model findings and remediations |
| [`RUNBOOK.md`](RUNBOOK.md) | Deployment order (resume at Step 3) |
| [`baseline.md`](baseline.md) | Frozen Phase 0 numbers |
