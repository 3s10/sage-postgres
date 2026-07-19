# NapMem Fix Plan — Round 2 (Review @ `97c9a99`)

**Date:** 2026-07-19  
**Source:** Adversarial review session 2026-07-19 (post-remediation audit)  
**Implementers:** start with [`JUNIOR_DEV_FULL_GUIDE_R2.md`](JUNIOR_DEV_FULL_GUIDE_R2.md)

Each item: **verify → fix → definition of done → test**.  
Each fix has an open PR — merge **top to bottom**.

| Priority | ID | PR | Branch |
|---|---|---|---|
| P0 | R-S1, R-S2 | [#23](https://github.com/3s10/sage-postgres/pull/23) | `fix/napmem-schema-grants` |
| P1 | R-S3 | [#24](https://github.com/3s10/sage-postgres/pull/24) | `fix/stats-profile-storage` |
| P1 | R-S4 | [#25](https://github.com/3s10/sage-postgres/pull/25) | `fix/sanitize-tool-errors` |
| P1 | R-S5 | [#26](https://github.com/3s10/sage-postgres/pull/26) | `fix/llm-url-local-guard` |
| P1 | R-R1 | [#27](https://github.com/3s10/sage-postgres/pull/27) | `fix/embedding-validation-parity` |
| P2 | R-R2 | [#28](https://github.com/3s10/sage-postgres/pull/28) | `fix/message-reasoning-max-length` |
| P1 | R-R3, R-R4 | [#29](https://github.com/3s10/sage-postgres/pull/29) | `fix/worker-batch-robustness` |
| P3 | R-E1 | [#30](https://github.com/3s10/sage-postgres/pull/30) | `fix/hybrid-fts-single-parse` |
| P2 | R-R5 | [#31](https://github.com/3s10/sage-postgres/pull/31) | `fix/client-prefetch-warnings` |

---

## F-R-S1 — NapMem table grants (P0)

**Issue:** R-S1  
**PR doc:** [`pr-r-s1-schema-grants.md`](pr-r-s1-schema-grants.md)

**Verify:**

```bash
grep 14_napmem schema/deploy_schema.sh || echo MISSING
psql "$SAGE_DSN" -c "SELECT 1 FROM consolidation_state LIMIT 1"  # fails before fix
```

**Fix:** Add `schema/14_napmem_grants.sql`; append to deploy script; extend gate_01.

**Done:** Fresh deploy + `sage_app` DSN can read/write worker tables; `api_key_hash` still blocked.

---

## F-R-S2 — Profile doc column grants (P0)

**Issue:** R-S2 (same PR as R-S1)

**Verify:**

```bash
psql "$SAGE_DSN" -c "SELECT profile_doc FROM profiles LIMIT 0"  # fails before fix
curl -H "Authorization: Bearer $KEY" http://127.0.0.1:8744/api/v1/profile/doc
```

**Fix:** Column-scoped GRANT on `profile_doc`, `profile_doc_updated_at`.

**Done:** Profile doc GET/UPDATE works without full `profiles` SELECT.

---

## F-R-S3 — Tenant-scoped stats storage (P1)

**Issue:** R-S3  
**PR doc:** [`pr-r-s3-stats-scoped.md`](pr-r-s3-stats-scoped.md)

**Verify:** `GET /api/v1/stats` returns `database_size_total` (whole DB leak).

**Fix:** Replace with `profile_storage_bytes` (sum of fact text + message content bytes for this profile).

**Test:** `pytest tests/test_stats_endpoint.py -q`

---

## F-R-S4 — Sanitize tool errors (P1)

**Issue:** R-S4  
**PR doc:** [`pr-r-s4-tool-errors.md`](pr-r-s4-tool-errors.md)

**Fix:** Return generic `"memory tool failed"` from `handle_tool_call`.

**Test:** `pytest tests/test_tools_and_profile.py::test_tool_http_failure_returns_error_json -q`

---

## F-R-S5 — LLM URL local guard (P1)

**Issue:** R-S5  
**PR doc:** [`pr-r-s5-llm-url-guard.md`](pr-r-s5-llm-url-guard.md)

**Fix:** `assert_llm_url_allowed()` in `sage_llm.py`; opt-out via `SAGE_LLM_ALLOW_REMOTE=1`.

**Test:** `pytest tests/test_sage_llm.py -q`

---

## F-R-R1 — Embedding validation on /memory/context (P1)

**Issue:** R-R1  
**PR doc:** [`pr-r-r1-embedding-validation.md`](pr-r-r1-embedding-validation.md)

**Fix:** Shared `_validate_search_embedding()` for search + context endpoints.

**Test:** `pytest tests/test_server_security.py::test_zero_embedding_rejected_on_context -q`

---

## F-R-R2 — Reasoning field max length (P2)

**Issue:** R-R2  
**PR doc:** [`pr-r-r2-reasoning-max.md`](pr-r-r2-reasoning-max.md)

**Fix:** `max_length=1048576` on `AppendMessageRequest.reasoning`.

**Test:** `pytest tests/test_server_security.py::test_reasoning_size_limit_enforced -q`

---

## F-R-R3 + F-R-R4 — Worker batch robustness (P1)

**Issues:** R-R3, R-R4  
**PR doc:** [`pr-r-r3-r4-worker-batch.md`](pr-r-r3-r4-worker-batch.md)

**R-R3:** Reconcile `LlmError` → `"deferred"`, do not advance checkpoint.  
**R-R4:** Phase 3 counters += `batch_written`, not `len(records)`.

**Test:** `pytest tests/test_consolidate_unit.py::test_reconcile_returns_deferred_when_llm_fails -q`

---

## F-R-E1 — Hybrid FTS single parse (P3)

**Issue:** R-E1  
**PR doc:** [`pr-r-e1-hybrid-fts.md`](pr-r-e1-hybrid-fts.md)

**Fix:** CTE in `_keyword_rows` so `websearch_to_tsquery` runs once.

**Test:** `pytest tests/test_hybrid_search.py -q`

---

## F-R-R5 — Prefetch failure logging (P2)

**Issue:** R-R5  
**PR doc:** [`pr-r-r5-prefetch-warnings.md`](pr-r-r5-prefetch-warnings.md)

**Fix:** One WARNING log per session when prefetch fails.

**Test:** `pytest tests/test_tools_and_profile.py::test_profile_doc_failure_degrades_silently -q`

---

## After all PRs merge

1. Re-run `bash schema/deploy_schema.sh` on production (applies `14_napmem_grants.sql`)
2. `python tests/run_all_gates.py --require-live`
3. Proceed with RUNBOOK Step 3 (extraction spike)
