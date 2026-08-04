# NapMem Fix Plan — Round 8 (Adversarial review @ `78119cb`)

**Date:** 2026-08-03  
**Source:** Full adversarial review (Bugbot + security audit + code review)  
**Implementers:** start with [`JUNIOR_DEV_FULL_GUIDE_R8.md`](JUNIOR_DEV_FULL_GUIDE_R8.md)

Merge PRs **top to bottom** (same train as R3/R7).

| Priority | ID | PR | Branch | Type |
|---|---|---|---|---|
| P1 | R8-S1 | [#59](https://github.com/3s10/sage-postgres/pull/59) | `fix/r8-s1-production-guards` | code |
| P2 | R8-R1 | [#60](https://github.com/3s10/sage-postgres/pull/60) | `fix/r8-r1-messages-profile-scope` | code |
| P1 | R8-S2 | [#61](https://github.com/3s10/sage-postgres/pull/61) | `fix/r8-s2-store-zero-embedding` | code |
| P2 | R8-H1 | [#62](https://github.com/3s10/sage-postgres/pull/62) | `fix/r8-h1-hermes-client-hardening` | code |
| — | pack | [#63](https://github.com/3s10/sage-postgres/pull/63) | `docs/r8-adversarial-review-pack` | docs |

**Deferred (not in this train):**

| ID | Finding | Why deferred |
|---|---|---|
| R8-S3 | API key rotation/revocation endpoint | New feature; needs schema + ops runbook |
| R8-S4 | Shared rate limit (Redis) | Horizontal scale only; document in OPERATIONS |
| R8-S5 | Procedural memory (skills) | Gated on Phase S0 per `docs/skills/PRD.md` |

---

## F-R8-S1 — Production startup guards (P1)

**PR doc:** [`pr-r8-s1-production-guards.md`](pr-r8-s1-production-guards.md)

**Verify:**

```powershell
$env:PYTHONPATH = "src"
python -m pytest tests/test_production_guards.py -q
```

---

## F-R8-R1 — Message SQL profile scope (P2)

**PR doc:** [`pr-r8-r1-messages-profile-scope.md`](pr-r8-r1-messages-profile-scope.md)

**Verify:**

```powershell
$env:SAGE_TEST_DSN = "postgresql://sage_app@localhost/sage_test"
python -m pytest tests/test_tenant_http_isolation.py::test_cross_tenant_get_messages_blocked -q
```

---

## F-R8-S2 — Store zero embedding guard (P1)

**PR doc:** [`pr-r8-s2-store-zero-embedding.md`](pr-r8-s2-store-zero-embedding.md)

**Verify:**

```powershell
python -m pytest tests/test_store_embedding_guard.py -q
```

---

## F-R8-H1 — Hermes client hardening (P2)

**PR doc:** [`pr-r8-h1-hermes-client-hardening.md`](pr-r8-h1-hermes-client-hardening.md)

**Verify:**

```powershell
python -m pytest tests/test_hermes_client_hardening.py tests/test_prefetch_budget.py -q
```

---

## Hermes direct plugin status (post-R8)

**Ready today** with no further code for basic turn-by-turn memory:

1. Deploy SAGE server + Postgres on host VM
2. Run `client/hermes/memory_provider/install_memory_provider.ps1` (Windows) or copy plugin to `~/.hermes/plugins/sage-postgres/`
3. Create `~/.hermes/sage.env` (mode 600) with `SAGE_BASE_URL`, `SAGE_API_KEY`, `SAGE_AGENT_ID`
4. Set `memory.provider: sage-postgres` in Hermes config
5. Restart Hermes — `prefetch()` + `sync_turn()` run automatically

**Optional:** `SAGE_TOOL_TIER=full` in `sage.env` enables memory navigation tools (human opt-in only).

**Not yet:** procedural skills layer (Phase S0–S5 in `docs/skills/PLAN.md`).
