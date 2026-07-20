# Adversarial Review — Round 3

**Date:** 2026-07-20  
**Base:** `fd14363` (Round 2 remediation complete)  
**Verdict:** **APPROVE WITH CONDITIONS** — 15 actionable items, 3 docs-only ceilings

Full remediation: [`FIX_PLAN_R3.md`](FIX_PLAN_R3.md) · Junior entry: [`JUNIOR_DEV_FULL_GUIDE_R3.md`](JUNIOR_DEV_FULL_GUIDE_R3.md)

---

## Executive summary

Round 2 closed fresh-install grants, stats leak, tool errors, LLM URL guard, and worker batch bugs. Round 3 addresses **remaining intrinsic memory-system risks** (prompt injection surface, embedding integrity), **worker idempotency**, **ops visibility**, and **performance footguns**.

Single-tenant production: safe to merge and deploy. Multi-tenant / fleet worker: merge P1 items (#33, #34, #37, #38, #44) before enabling consolidation at scale.

---

## Findings → PRs

| ID | Sev | Category | PR |
|---|---|---|---|
| R3-R1 | Medium | Robustness | #33 |
| R3-R2 | Low | Robustness | #34 |
| R3-R3 | Low | Robustness | #35 |
| R3-R4 | Low | Security | #36 |
| R3-S1 | Medium | Security/Purpose | #37 |
| R3-S2 | Medium | Security/Purpose | #38 |
| R3-S3 | Low | Security | #39 (docs) |
| R3-S4 | Medium | Ops | #40 (docs) |
| R3-S5 | Low | Security | #41 |
| R3-S6 | Low | Ops | #42 |
| R3-P1 | Medium | Purpose/Perf | #43 |
| R3-P2 | Medium | Performance | #44 |
| R3-P3 | Low | Performance | #45 (docs) |
| R3-P4 | Low | Performance | #46 |
| R3-P5 | Low | Ops | #47 |

---

## Definition of “review closed”

Round 3 is **closed** when:

- [ ] All PRs #33–#48 merged
- [ ] Client provider reinstalled on agent hosts
- [ ] Server restarted; optional `SAGE_VERIFY_STORE_EMBEDDINGS=on` evaluated
- [ ] `results.md` updated with Round 3 close-out entry
