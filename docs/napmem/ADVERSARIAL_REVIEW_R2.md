# NapMem Adversarial Review — Round 2

**Date:** 2026-07-19  
**Repo:** `3s10/sage-postgres` @ `97c9a99`  
**Scope:** Post-remediation audit (Round 1 merged; CI green)  
**Method:** jCodemunch index + code-path tracing + schema grant audit  
**Verdict:** **REQUEST CHANGES** — 2 high (schema grants), 7 medium, 2 low  
**Remediation:** PRs [#23](https://github.com/3s10/sage-postgres/pull/23)–[#31](https://github.com/3s10/sage-postgres/pull/31)

---

## Executive summary

Round 1 (issues #8–#13) fixed rollout blockers. Round 2 found **permission gaps on fresh installs** and **robustness edge cases** that do not show up when production grants were applied manually.

| Area | Round 2 grade |
|---|---|
| Security | B+ → A- after PRs #23–#26 |
| Efficiency | A- (minor FTS duplication) |
| Robustness | B → A- after PRs #27–#29, #31 |
| Docs/CI | B (gate did not verify sage_app grants) |

---

## High severity

### R-S1 — Missing grants on NapMem tables

**Assertion:** `consolidation_state` and `topic_tracks` are created after `07_roles.sql`; no GRANT follows.

**Example:**

```bash
grep GRANT schema/10_records.sql schema/11_tracks.sql  # empty
psql "$SAGE_DSN" -c "SELECT 1 FROM consolidation_state LIMIT 1"
# ERROR: permission denied for table consolidation_state
```

**Reasoning:** Worker and Phase 3 endpoints fail on any database installed only via `deploy_schema.sh`.

**Fix:** PR #23 — `14_napmem_grants.sql`

---

### R-S2 — Profile doc blocked for sage_app

**Assertion:** Phase 3 reads `profiles.profile_doc` but `REVOKE SELECT ON profiles` blocks all columns.

**Example:** `GET /api/v1/profile/doc` → 503/permission denied on fresh install.

**Reasoning:** Column-scoped GRANT exposes only `profile_doc` columns, not `api_key_hash`.

**Fix:** PR #23 (same migration)

---

## Medium severity

| ID | Summary | PR |
|---|---|---|
| R-S3 | Stats leaked `pg_database_size()` | #24 |
| R-S4 | Tool errors returned `str(exc)` | #25 |
| R-S5 | No guard on public `SAGE_LLM_URL` | #26 |
| R-R1 | Zero embedding accepted on `/memory/context` | #27 |
| R-R2 | Unbounded `reasoning` field | #28 |
| R-R3 | Reconcile LLM failure stored duplicates | #29 |
| R-R4 | Phase 3 counters used `len(records)` | #29 |
| R-R5 | Prefetch failures silent | #31 |

Each item has **example + reasoning + fix steps** in [`FIX_PLAN_R2.md`](FIX_PLAN_R2.md).

---

## Low severity

| ID | Summary | PR |
|---|---|---|
| R-E1 | Double `websearch_to_tsquery` parse | #30 |

---

## Round 1 status (unchanged)

All C1–C3, I1–I6, S-H1, S-H2 findings from [`ADVERSARIAL_REVIEW.md`](ADVERSARIAL_REVIEW.md) remain **fixed** at `97c9a99`.

---

## Recommended merge order

See [`JUNIOR_DEV_TASKS_R2.md`](JUNIOR_DEV_TASKS_R2.md). **PR #23 first** — run `14_napmem_grants.sql` on production after merge.
