# NapMem Fix Plan — Round 3 (Review @ `fd14363`)

**Date:** 2026-07-20  
**Source:** Adversarial review session 2026-07-20 (post-Round 2 audit)  
**Implementers:** start with [`JUNIOR_DEV_FULL_GUIDE_R3.md`](JUNIOR_DEV_FULL_GUIDE_R3.md)

Each item: **verify → fix → definition of done → test**.  
Merge PRs **top to bottom** (same train as Round 2).

| Priority | ID | PR | Branch | Type |
|---|---|---|---|---|
| P1 | R3-R1 | [#33](https://github.com/3s10/sage-postgres/pull/33) | `fix/reconcile-malformed-skip` | code |
| P1 | R3-R2 | [#34](https://github.com/3s10/sage-postgres/pull/34) | `fix/worker-batch-rollback` | code |
| P2 | R3-R3 | [#35](https://github.com/3s10/sage-postgres/pull/35) | `fix/episodic-sync-warnings` | code |
| P2 | R3-R4 | [#36](https://github.com/3s10/sage-postgres/pull/36) | `fix/get-messages-profile-scope` | code |
| P1 | R3-S1 | [#37](https://github.com/3s10/sage-postgres/pull/37) | `fix/memory-context-untrusted-framing` | code |
| P1 | R3-S2 | [#38](https://github.com/3s10/sage-postgres/pull/38) | `fix/store-embedding-guard` | code |
| P3 | R3-S3 | [#39](https://github.com/3s10/sage-postgres/pull/39) | `docs/auth-hash-boundary` | docs |
| P3 | R3-S4 | [#40](https://github.com/3s10/sage-postgres/pull/40) | `docs/sage-env-key-hardening` | docs |
| P2 | R3-S5 | [#41](https://github.com/3s10/sage-postgres/pull/41) | `fix/trusted-proxy-xff` | code |
| P2 | R3-S6 | [#42](https://github.com/3s10/sage-postgres/pull/42) | `fix/llm-remote-guard-warning` | code |
| P2 | R3-P1 | [#43](https://github.com/3s10/sage-postgres/pull/43) | `fix/legacy-turn-facts-warning` | code |
| P1 | R3-P2 | [#44](https://github.com/3s10/sage-postgres/pull/44) | `fix/worker-advisory-lock-scope` | code |
| P3 | R3-P3 | [#45](https://github.com/3s10/sage-postgres/pull/45) | `docs/rate-limit-scaling` | docs |
| P2 | R3-P4 | [#46](https://github.com/3s10/sage-postgres/pull/46) | `fix/batch-store-chunking` | code |
| P2 | R3-P5 | [#47](https://github.com/3s10/sage-postgres/pull/47) | `fix/stats-storage-complete` | code |
| — | pack | [#48](https://github.com/3s10/sage-postgres/pull/48) | `docs/napmem-review-r3` | docs |

---

## F-R3-R1 — Malformed reconcile → skip (P1)

**PR doc:** [`pr-r3-r1-reconcile-malformed.md`](pr-r3-r1-reconcile-malformed.md)

**Verify (broken on main):** LLM returns `{"action":"update"}` without `target_id` → duplicate fact stored.

**Fix:** Return `"skipped"` for malformed update/merge/unknown actions.

**Done:** `test_reconcile_malformed_update_skips_not_stores` passes.

**Test:**

```powershell
$env:PYTHONPATH = "src"
python -m pytest tests/test_consolidate_unit.py::test_reconcile_malformed_update_skips_not_stores -q
```

---

## F-R3-R2 — Batch rollback on defer (P1)

**PR doc:** [`pr-r3-r2-worker-batch-rollback.md`](pr-r3-r2-worker-batch-rollback.md)

**Fix:** Raise `_BatchDeferred` inside batch transaction to roll back partial stores.

**Done:** Mid-batch defer leaves zero committed rows from that batch.

**Test:** `python -m pytest tests/test_consolidate_unit.py -q`

---

## F-R3-R3 — Episodic sync WARNING (P2)

**PR doc:** [`pr-r3-r3-episodic-warnings.md`](pr-r3-r3-episodic-warnings.md)

**Test:** `python -m pytest tests/test_sync_turn.py::test_episodic_failure_logs_warning_once -q`

---

## F-R3-R4 — get_messages profile scope (P2)

**PR doc:** [`pr-r3-r4-get-messages-scope.md`](pr-r3-r4-get-messages-scope.md)

**Test:** `python -m pytest tests/test_tenant_http_isolation.py::test_cross_tenant_get_messages_blocked -q` (live DB)

---

## F-R3-S1 — Untrusted memory framing (P1)

**PR doc:** [`pr-r3-s1-memory-untrusted-framing.md`](pr-r3-s1-memory-untrusted-framing.md)

**Test:** `python -m pytest tests/test_prefetch_budget.py::test_memory_context_marks_untrusted_data -q`

---

## F-R3-S2 — Store embedding guard (P1)

**PR doc:** [`pr-r3-s2-store-embedding-guard.md`](pr-r3-s2-store-embedding-guard.md)

**Production recommendation:** set `SAGE_VERIFY_STORE_EMBEDDINGS=on` or `SAGE_REEMBED_ON_STORE=on` on SAGE host after merge.

**Test:** `python -m pytest tests/test_store_embedding_guard.py -q`

---

## F-R3-S3 / F-R3-S4 / F-R3-P3 — Documented ceilings (P3)

Docs-only PRs. No deploy step. See SECURITY_REVIEW Round 3 sections and RUNBOOK ops notes.

---

## F-R3-S5 — Trusted proxy XFF (P2)

**PR doc:** [`pr-r3-s5-trusted-proxy-xff.md`](pr-r3-s5-trusted-proxy-xff.md)

**Env:** `SAGE_TRUSTED_PROXY_IPS=127.0.0.1,::1` (default)

**Test:** `python -m pytest tests/test_client_ip.py -q`

---

## F-R3-S6 — Remote LLM WARNING (P2)

**PR doc:** [`pr-r3-s6-llm-remote-warning.md`](pr-r3-s6-llm-remote-warning.md)

**Test:** `python -m pytest tests/test_sage_llm.py::test_remote_allow_logs_warning_once -q`

---

## F-R3-P1 — Legacy dual-write WARNING (P2)

**PR doc:** [`pr-r3-p1-legacy-warning.md`](pr-r3-p1-legacy-warning.md)

**Test:** `python -m pytest tests/test_sync_turn.py::test_legacy_on_logs_warning_once -q`

---

## F-R3-P2 — Worker lock scope (P1)

**PR doc:** [`pr-r3-p2-worker-lock-scope.md`](pr-r3-p2-worker-lock-scope.md)

**Done:** LLM extraction never runs under profile advisory lock.

---

## F-R3-P4 — Batch store chunking (P2)

**PR doc:** [`pr-r3-p4-batch-chunking.md`](pr-r3-p4-batch-chunking.md)

**Test:** `python -m pytest tests/test_batch_store_chunking.py -q`

---

## F-R3-P5 — Stats storage complete (P2)

**PR doc:** [`pr-r3-p5-stats-storage.md`](pr-r3-p5-stats-storage.md)

**Test:** `python -m pytest tests/test_stats_endpoint.py -q` (live DB)

---

## After merge

1. Reinstall client provider on agent hosts (PRs #35, #37, #43 touch client).
2. Restart `sage-mcp.service` on SAGE host.
3. Optional: enable `SAGE_VERIFY_STORE_EMBEDDINGS=on` on production.
4. Append results to [`results.md`](results.md).
