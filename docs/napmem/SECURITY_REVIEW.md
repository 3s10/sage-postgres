# NapMem Security Review

**Date:** 2026-07-19  
**Repo:** `3s10/sage-postgres` @ `bc3c2d5`  
**Scope:** Full codebase with NapMem Phases 0–4 changes (server, worker, client, schema, CI)  
**Method:** Static analysis, role/RLS audit, threat modeling on new endpoints and worker path  
**Summary:** **0 Critical · 2 High · 6 Medium · 5 Low**

NapMem does not introduce a new trust boundary class — agents still authenticate with profile-scoped API keys over TLS. New risk surface: background worker LLM processing, optional client tools, `/api/v1/stats`, and consolidation’s cross-table reads.

---

## Findings summary

| ID | Severity | Title | Component |
|---|---|---|---|
| S-H1 | **High** | Auth-failure rate limit keyed on loopback IP behind nginx | `sage_mcp_server.py` |
| S-H2 | **High** | Worker needs profile enumeration; easy to over-grant | `sage_consolidate.py`, `07_roles.sql` |
| S-M1 | Medium | `/api/v1/stats` exposes database-wide size to any authenticated profile | `GET /api/v1/stats` |
| S-M2 | Medium | Consolidation LLM receives raw episodic message text | `sage_consolidate.py` |
| S-M3 | Medium | Tool error responses include exception strings | `handle_tool_call` |
| S-M4 | Medium | No server-side cap on message `content` length beyond guard defaults | episodic API |
| S-M5 | Medium | `sage.env` stores API key plaintext on agent hosts | client install |
| S-M6 | Medium | Multi-worker rate limit is per-process (documented) | `sage_mcp_server.py` |
| S-L1 | Low | `database_size_total` useful for reconnaissance | stats endpoint |
| S-L2 | Low | Topic/profile endpoints leak existence timing | Phase 3 GETs |
| S-L3 | Low | Worker logs may include record snippets at INFO | `sage_consolidate.py` |
| S-L4 | Low | `SAGE_TOOL_TIER=full` expands agent-initiated query surface | client |
| S-L5 | Low | Checkpoint table readable under RLS per profile (expected) | `consolidation_state` |

Remediation details cross-reference [`FIX_PLAN.md`](FIX_PLAN.md) where code changes are required.

---

## High severity

### S-H1 — Shared auth-failure rate limit behind reverse proxy

**Description:** `_record_auth_failure` uses `request.client.host` (`sage_mcp_server.py:607`). Behind nginx on loopback, every client appears as `127.0.0.1`. An attacker can exhaust the auth-failure window for all users.

**Impact:** Denial of service for legitimate API key holders; brute-force masking (all failures bucket together).

**Remediation:** Honor `X-Forwarded-For` / `X-Real-IP` from trusted proxies only; fall back to direct client IP for local dev. Document nginx `proxy_set_header X-Real-IP $remote_addr`.

**Verify fix:** Two distinct external IPs with bad keys — independent throttle counters.

**Fixed:** See F-S-H1 in FIX_PLAN.

---

### S-H2 — Worker profile enumeration vs least privilege

**Description:** Worker must iterate profiles (`SELECT id FROM profiles`). `sage_app` explicitly cannot read `profiles` (Council Round 8). Operators may grant superuser or broad SELECT to “make it work”, exposing `api_key_hash` and provisioning metadata.

**Impact:** Credential exposure if worker DSN is over-provisioned.

**Remediation:** `list_profile_ids()` SECURITY DEFINER returning UUIDs only (preferred), or dedicated `sage_worker` role with column-limited view. Never grant worker the migrator or postgres role.

**Verify fix:** `\dp profiles` shows no SELECT for sage_app; worker DSN succeeds; `SELECT api_key_hash FROM profiles` fails for worker role.

**Fixed:** See F-C2 / F-S-H2.

---

## Medium severity

### S-M1 — Stats endpoint information disclosure

**Description:** Authenticated any-profile caller receives `pg_database_size()` for the **entire database**, not tenant-scoped storage.

**Impact:** Multi-tenant host: one profile learns total DB footprint (operator scaling signals, possibly other tenants’ scale).

**Mitigation options:**

1. Remove `database_size_total` or gate behind operator API key profile flag.
2. Replace with per-profile `pg_total_relation_size` sum over tenant tables only.
3. Accept risk for single-tenant deployment (current operator setup) — document in DATA_GOVERNANCE.

**Status:** Partially mitigated — field labeled honestly in code comment; still leaks in multi-tenant scenario.

---

### S-M2 — Worker sends episodic content to local LLM

**Description:** Extraction/reconciliation prompts include user/assistant message text. This matches design (local Lemonade only) but expands blast radius if `SAGE_LLM_URL` misconfigured to a cloud endpoint.

**Impact:** Personal data leaves trust zone if LLM URL wrong.

**Remediation:**

- Startup check: reject non-loopback/private `SAGE_LLM_URL` unless `SAGE_LLM_ALLOW_REMOTE=1`.
- RUNBOOK bold: worker LLM must be on SAGE host or same LAN.

**Verify:** Unit test URL validator in `sage_llm.py` or consolidate startup.

---

### S-M3 — Tool errors return raw exception text

**Description:** `handle_tool_call` returns `json.dumps({"error": str(exc)})` (`__init__.py:358`).

**Impact:** May leak stack-related paths, SQL fragments, or internal URLs to the model (and logs).

**Remediation:** Map to generic `"memory tool failed"` client-side; log detail at DEBUG server-side only.

---

### S-M4 — Episodic content size bounds

**Description:** Dual-write sends full turn text each message. Very large pasted content could stress DB and embeddings path on legacy blob write.

**Remediation:** Align with existing `guard_text` max lengths; reject oversize at API with 413.

**Verify:** POST message > limit → 413, no partial write.

---

### S-M5 — Plaintext API key in `sage.env`

**Description:** Pre-existing pattern; NapMem does not change it. Windows/Linux agent hosts hold bearer tokens in user-readable files.

**Impact:** Local compromise → memory API access.

**Remediation (ops):** OS-level ACL on `~/.hermes/sage.env`; consider OS keychain integration (separate project). Document in INSTALL.md threat model.

---

### S-M6 — Per-process rate limiting with `SAGE_WORKERS>1`

**Description:** Comment at `sage_mcp_server.py:542` documents limit is per worker without shared backend.

**Impact:** Effective limit = N × `SAGE_RATE_LIMIT_RPM` with N uvicorn workers.

**Remediation:** Document for production (single worker or Redis backend — out of scope unless needed).

---

## Low severity

| ID | Notes |
|---|---|
| S-L1 | Stats size field — see S-M1 |
| S-L2 | Topic list reveals project names — intended for authenticated user |
| S-L3 | Reduce log verbosity for record text at INFO |
| S-L4 | Tools increase query exfil surface; mitigated by tier=off default + F-I3 cap |
| S-L5 | consolidation_state is profile-scoped via RLS — correct |

---

## Controls verified (positive)

| Control | Evidence |
|---|---|
| Row-Level Security on all tenant tables | `gate_02_rls_isolation.py` |
| Profile ID from API key, never body | `authenticate()` pattern |
| SQL injection defenses | Parameterized asyncpg queries throughout |
| PII guard on write paths | `gate_10_pii_reject.py`, `sage_guard.py` |
| Cross-tenant HTTP blocked | `test_tenant_http_isolation.py` |
| Tools dark by default | `SAGE_TOOL_TIER=off` |
| TLS termination pattern | nginx → loopback uvicorn |
| Supersede vs delete | Reversible merges, no hard delete of facts |
| pgAudit schema present | `02_pgaudit.sql` |

---

## NapMem-specific threat scenarios

| Scenario | Likelihood | Impact | Mitigation status |
|---|---|---|---|
| Worker LLM pointed at cloud API | Low (misconfig) | High | Needs S-M2 startup guard |
| Duplicate conversations break audit trail | Medium (C3 bug) | Medium | Fix F-C3 |
| Untrained model tool spam | Medium when tier=full | Low–Med | Fix F-I3 |
| Auth rate limit DoS behind nginx | Medium | High | Fix S-H1 |
| Over-privileged worker DSN | Medium | High | Fix S-H2 |
| Stale superseded fact retrieved via tool | Low | Low | Fix F-I6 |

---

## Sign-off criteria

Security review passes for NapMem fleet rollout when:

1. S-H1 and S-H2 remediated and tested.
2. S-M2 URL guard or documented operator checklist signed.
3. S-M3 generic tool errors shipped.
4. C1–C3 fixed (security-relevant for provenance integrity).
5. No new Critical/High findings from repeat audit on fix branch.

---

## Related documents

- [`ADVERSARIAL_REVIEW.md`](ADVERSARIAL_REVIEW.md) — full code/doc audit
- [`ADVERSARIAL_REVIEW_R2.md`](ADVERSARIAL_REVIEW_R2.md) — Round 2 audit (2026-07-19 @ `97c9a99`)
- [`FIX_PLAN.md`](FIX_PLAN.md) — remediation steps and tests
- [`FIX_PLAN_R2.md`](FIX_PLAN_R2.md) — Round 2 remediation (PRs #23–#31)
- [`docs/DATA_GOVERNANCE.md`](../DATA_GOVERNANCE.md) — PII and profile tiers
- [`docs/DEPLOYMENT.md`](../DEPLOYMENT.md) — TLS and nginx hardening

---

## Round 2 update (2026-07-19 @ `97c9a99`)

Post-remediation audit found **fresh-install grant gaps** and **medium robustness issues**.

| ID | Was | Fix PR | Status |
|---|---|---|---|
| R-S1/R-S2 | Missing NapMem table + profile_doc grants | #23 | Open |
| R-S3 / S-M1 | `database_size_total` whole-DB leak | #24 | Open |
| R-S4 / S-M3 | Tool `str(exc)` leak | #25 | Open |
| R-S5 / S-M2 | No public LLM URL guard | #26 | Open |
| S-H1, S-H2 | Auth IP + worker list | Round 1 | **Fixed** |

**Round 2 sign-off:** merge PRs #23–#26 minimum before multi-tenant hosting; #27–#31 before worker quality gate.

---

<<<<<<< HEAD
## Round 3 — R3-P3: In-memory rate limits (per-process ceiling)

**Date:** 2026-07-20 @ `fd14363`  
**Severity:** Low at `SAGE_WORKERS=1` · Medium if horizontally scaled without shared backend

Rate limits are per-process (`_rate_limit_windows`). `SAGE_WORKERS>1` exits at import (`tests/test_module_reload.py`).

**Mitigations:** single worker per host; nginx TLS termination.

**Upgrade path:** `SAGE_RATE_LIMIT_BACKEND=redis` (future PR) for multi-replica.

**Definition of fixed (future):** shared backend + test proving two processes share one counter.

**Verify:** `grep SAGE_WORKERS src/sage_mcp_server.py` and `pytest tests/test_module_reload.py -q`
=======
## Round 3 — R3-S3: `api_key_hash` crosses app boundary (accepted risk)

**Date:** 2026-07-20 @ `fd14363`  
**Severity:** Low (single-tenant) · Medium (multi-tenant hosting)  
**Component:** `src/sage_auth.py::verify_bearer_token`

### Description

`verify_api_key()` returns `api_key_hash` to Python; Argon2 verification runs in the app process. A memory dump after auth may contain the hash for the matched prefix.

### Impact

Offline cracking if DB **and** process memory are compromised together. Does not bypass RLS or grant cross-tenant access.

### Accepted for now (ponytail ceiling)

Documented in code (`ponytail:` comment in `sage_auth.py`). Single-tenant operator deployment accepts this tradeoff.

### Upgrade path (when multi-tenant)

1. **`pg_argon2`** extension — verify inside Postgres; app never receives hash bytes.
2. **Sidecar auth service** — dedicated process with minimal attack surface; MCP server receives only `profile_id` JWT.
3. **Short-lived tokens** — mint session tokens after one-time Argon2 verify; reduce hash lifetime in app memory.

### Definition of fixed (future PR)

- [ ] `verify_bearer_token` returns `profile_id` without fetching `api_key_hash` into Python
- [ ] Existing auth tests pass (timing-safe miss path preserved)
- [ ] `SELECT api_key_hash` still denied for `sage_app`

### Verify current state

```bash
grep "api_key_hash" src/sage_auth.py
psql "$SAGE_DSN" -c "SELECT api_key_hash FROM profiles LIMIT 0"  # must fail for sage_app
```

**This PR:** documentation only — no code change until upgrade path is chosen.
>>>>>>> origin/main
