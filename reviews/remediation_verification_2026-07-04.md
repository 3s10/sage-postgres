# Remediation verification + PII fix — 2026-07-04

Branch: `fix/fable-review-remediation`. This note records (1) verification of the
in-flight Fable-review remediation that was uncommitted in the working tree, and
(2) one additional defect found and fixed during that verification.

## 1. Fable review remediation — verified and committed

The working tree contained finished-but-uncommitted fixes for all six Fable
review findings. Each was read and checked for correctness before committing.

| ID | File(s) | Fix | Verified |
|----|---------|-----|----------|
| **H-1** | `src/hermes_ingest.py` | On a `text_hash` conflict the fact upsert keeps the pre-existing id, so the batch's freshly generated id may not exist in `facts`; using it for the embedding FK aborted the whole batch and broke idempotent re-ingest. Now resolves the surviving id per row via a `text_hash` lookup before the embedding upsert. | Batch is single-profile (all rows share the `profile_id` arg in `ingest_memory_md`), so `batch[0]["profile_id"]` and the `text_hash` lookup are safe; within-batch duplicate hashes are absorbed by the embedding `ON CONFLICT`. ✅ |
| **M-1** | `src/sage_auth.py`, `src/sage_mcp_server.py` | (a) Verify a fixed decoy Argon2 hash on a prefix miss so a missing prefix costs the same work as a wrong secret — removes the prefix-existence timing oracle. (b) Per-source-IP *failed-auth* rate limit checked before the Argon2 verify, bounding password-hashing CPU under a bad-token flood without throttling legitimate clients (they never fail, so never enter the failure window). | Auth-failure window is separate (`authfail:<ip>`) from the per-profile window (`pid:<profile>`); read-only check + record-on-failure means success paths never touch it. ✅ |
| **M-2** | `src/sage_mcp_server.py` | Rate limiter is per-process; multi-worker without a shared backend is already rejected at startup. Comment clarifies the constraint. | Startup guard present; note added. ✅ |
| **M-3** | `src/sage_mcp_server.py` | `_tune_hnsw_ef_search()` raises `hnsw.ef_search` (transaction-local via `set_config(..., true)`) so recall holds as `top_k` approaches/exceeds the pgvector default of 40, without leaking the setting onto a pooled connection. | Transaction-local; applied in `/memory/search` and `/memory/context`. ✅ |
| **M-4** | `src/sage_mcp_server.py` | `/memory/context` can scope recent messages to one conversation via an optional `conversation_id`; omitted → profile-global recency (backward compatible). | Optional field, UUID-parsed, two query paths. ✅ |
| **M-5** | `schema/08_retention.sql`, `schema/deploy_schema.sh` | Optional per-fact `expires_at` + RLS-scoped `prune_expired_facts()`. The schema file existed but was **missing from the deploy list** — added, so retention actually deploys. | `08_retention.sql` now in `FILES` array. ✅ |

Rate-limiter refactor (M-1/M-2) also converts the per-window store from `list`
(O(n) `pop(0)`) to `collections.deque` (O(1) `popleft`) and moves stale-key
eviction to an amortized sweep every 256 admits. Correct and a minor perf win.

## 2. New defect found and fixed — PII REDACT span misalignment

**File:** `src/pii_guard.py`. **Severity:** medium (privacy). **Status:** fixed +
regression test.

`apply_policy(..., REDACT)` called `find_pii(text)`, which runs a second scan over
the **evasion-normalized** form (`"a [at] b [dot] com"` → `"a@b.com"`) when the
first verbatim pass finds nothing. The returned hit spans are relative to the
*normalized* string, but redaction was applied to the *original* text. Because
normalization changes length, the spans misaligned and REDACT mode left
obfuscated PII exposed.

Reproduced before fix:
```
apply_policy("email me at bob (at) corp (dot) com thanks", REDACT)
  -> "email me [REDACTED-EMAIL]corp (dot) com thanks"   # "corp" leaked
```

**Fix:** `_find_pii_with_source()` returns `(scanned_text, hits)` where the spans
are relative to `scanned_text`; `apply_policy` redacts against `scanned_text`, so
the normalized+redacted form is returned and the PII is actually removed. REJECT
mode (the default `SAGE_PII_POLICY`) is unchanged — it raises on any hit and never
used spans. Detection (`find_pii`/`pii_kinds`) is behaviorally identical.

After fix (and added to the module self-check):
```
apply_policy("email me at bob (at) corp (dot) com thanks", REDACT)
  -> "email me@[REDACTED-EMAIL] thanks"                 # no PII; "corp"/"bob" gone
```

## 3. What was verified here vs. what needs the deploy box

- **Verified offline:** all modified Python parses; `deploy_schema.sh` bash syntax;
  `pii_guard.py` self-check + the fixture-free `test_pii_guard.py` / `test_guard.py`
  unit tests (10 passed).
- **Not runnable here (requires a live PostgreSQL 16 + pgvector):** the integration
  gates — `gate_02_rls_isolation`, `gate_03_api_key`, `gate_04_connection_stress`,
  `gate_07_hnsw_perf`, `gate_10_pii_reject`, `gate_12_ingest_import`, and
  `tests/run_all_gates.py --require-live`. **Run these on the sage-server VM before
  production**, per `README.md`. In particular they exercise the H-1 ingest path,
  the M-1 auth paths, and the M-3 HNSW recall under real data.
