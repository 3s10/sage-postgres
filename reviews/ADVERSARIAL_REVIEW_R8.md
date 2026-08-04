# Adversarial Review R8 — SAGE PostgreSQL @ `78119cb`

**Date:** 2026-08-03  
**Repo:** `3s10/sage-postgres`  
**Scope:** Full codebase + Hermes MemoryProvider integration  
**Methods:** jCodemunch index, security audit subagent, code health metrics

## Verdict

**REQUEST CHANGES** — no critical RLS bypass or SQL injection found; **4 code PRs**
required before production hardening is complete. Hermes direct plugin memory is
**already functional**; procedural skills remain future work (Phase S0 gated).

---

## Executive summary

| Axis | Grade | Notes |
|---|---|---|
| Security | B+ | Strong RLS + parameterized SQL; gaps in key lifecycle and prod guards |
| Simplicity | B | 947 symbols, avg complexity 3.6; `memory_context` is the hotspot (CC=53) |
| Hermes plugin | **Ready** | `SagePostgresMemoryProvider` implements full contract |
| Documentation | A- | R7 guides exist; R8 train adds junior-dev rebuild docs |

---

## Findings (severity-ranked)

### High — fixed in R8 train

| ID | Finding | Fix PR |
|---|---|---|
| R8-S1 | Production allows PII off, verify off, non-loopback bind, uncapped export | #59 |
| R8-S2 | Store accepts zero embeddings; search rejects them | #61 |
| R8-R1 | Message endpoints rely on RLS alone for tenant scope | #60 |
| R8-H1 | Hermes client: no sage.env permission check; profile doc lacks untrusted banner | #62 |

### High — deferred

| ID | Finding | Recommendation |
|---|---|---|
| R8-S3 | No API key rotation/revocation | Add `POST /api/v1/profile/rotate-key` + audit log |
| R8-S4 | In-memory rate limits not multi-instance safe | Redis/nginx shared limiter for horizontal scale |

### Medium

| Finding | Status |
|---|---|
| Embedding verify can be disabled in prod | **Fixed** by R8-S1 startup guard |
| Prompt injection via stored memory | Partially mitigated (`stored_untrusted` + banners); skills amplify risk → Phase S |
| `verify_api_key` returns hash to app memory | Documented ceiling (R3-S3); long-term: verify in Postgres |
| Attachment PII scan 64 KiB bound | Accept for v2; document in OPERATIONS |

### Positive observations

- FORCE RLS on all tenant tables; `sage_app` without BYPASSRLS
- Parameterized queries; fact_type enum + DB CHECK
- Argon2id + decoy hash on prefix miss
- PII default `reject`; untrusted framing on context layers
- Gate suite `tests/run_all_gates.py` + tenant isolation tests
- Hermes contract verifier `scripts/verify_hermes_memory_contract.py`

---

## Hermes direct plugin assessment

**Can run today:** Yes.

```
memory.provider: sage-postgres
  → client/hermes/memory_provider/__init__.py
  → SagePostgresMemoryProvider(MemoryProvider)
```

Required client deps: `sentence-transformers`, Hermes `agent.memory_provider` base.

**Not required for basic plugin:** MCP HTTP server tools, sage-memory CLI, consolidation worker
(worker needed for L2/L3 rollup but L0 turn sync works without it).

**Further development recommended (not blocking):**

1. Procedural memory / skills (`docs/skills/PRD.md`) — only capability gap vs Tencent comparison
2. API key lifecycle (rotate/revoke)
3. Split `sage_mcp_server.py` inspect/HTML from API routes (debuggability; optional)

---

## Refactoring plan (simplicity / debuggability)

Priority order if continuing after R8:

| Step | Change | Why |
|---|---|---|
| 1 | Extract `sage_inspect.py` from `sage_mcp_server.py` (~200 lines HTML) | Cuts hotspot file; inspect is ops-only |
| 2 | Move production guards to `sage_config.py` | Single place for env validation |
| 3 | Keep `sage_retrieval.py` pattern — already done in R7-C5 | Good separation |
| 4 | Do **not** split consolidate further until skills land | Worker cohesion matters for extraction stage |

---

## Fix train

See [`docs/napmem/FIX_PLAN_R8.md`](../docs/napmem/FIX_PLAN_R8.md).

**Production bar unchanged:** `tests/run_all_gates.py --require-live` exits 0 on deployment server.
