# NapMem Fix Plan — Round 8 (Adversarial review @ `78119cb`)

**Date:** 2026-08-03 · **Status:** **COMPLETE** — merged to `main` 2026-08-04  
**Source:** Full adversarial review (Bugbot + security audit + code review)  
**Implementers:** [`JUNIOR_DEV_FULL_GUIDE_R8.md`](JUNIOR_DEV_FULL_GUIDE_R8.md)  
**Follow-on:** [`FIX_PLAN_R9.md`](FIX_PLAN_R9.md)

All items below merged via PRs #59–#68 unless noted.

| Priority | ID | PR | Branch | Type |
|---|---|---|---|---|
| P1 | R8-S1 | [#59](https://github.com/3s10/sage-postgres/pull/59) | `fix/r8-s1-production-guards` | code |
| P2 | R8-R1 | [#60](https://github.com/3s10/sage-postgres/pull/60) | `fix/r8-r1-messages-profile-scope` | code |
| P1 | R8-S2 | [#61](https://github.com/3s10/sage-postgres/pull/61) | `fix/r8-s2-store-zero-embedding` | code |
| P2 | R8-H1 | [#63](https://github.com/3s10/sage-postgres/pull/63) | `fix/r8-h1-hermes-client-hardening` | code |
| — | docs | [#62](https://github.com/3s10/sage-postgres/pull/62) | `docs/r8-adversarial-review-pack` | docs |
| P2 | R8-S3 | [#64](https://github.com/3s10/sage-postgres/pull/64) | IoC CLI `sage_admin.py` | code |
| P2 | R8-S4 | [#65](https://github.com/3s10/sage-postgres/pull/65) | Postgres rate limits | code |
| — | R8-S5 | [#66](https://github.com/3s10/sage-postgres/pull/66) | S0 baseline runner | docs |
| — | refactor | [#67–#68](https://github.com/3s10/sage-postgres/pull/68) | inspect + config extract | code |

**Originally deferred — now shipped:**

| ID | Was deferred as | Shipped as |
|---|---|---|
| R8-S3 | HTTP rotate endpoint | IoC-only `scripts/sage_admin.py` (#64) |
| R8-S4 | Redis rate limit | Postgres `rate_limit_hits` + `sage_rate_limit.py` (#65); atomic admit in R9 |

---

## Hermes direct plugin status (current)

**Ready today** for turn-by-turn memory — see [`FIX_PLAN_R9.md`](FIX_PLAN_R9.md) for production checklist.

**Not yet:** procedural skills scores (Phase S0 live run) and Phase S1+ extraction.

---

## Historical verify commands

See per-PR docs under `docs/napmem/pr-r8-*.md`. Gate bar:

```powershell
python tests/run_all_gates.py --require-live
```
