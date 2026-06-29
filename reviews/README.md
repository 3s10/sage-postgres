# SAGE Review Index

Adversarial and council review documents for `3s10/sage-postgres`.

| Document | Verdict | Notes |
|:---|:---|:---|
| `adversarial_review_v3.3_full_audit.md` | **REJECT** | Latest @ `c6bcf38`; jCodeMunch + dual adversarial pass |
| `adversarial_review_v3.2_skills_full_audit.md` | **REJECT** | Skills-guided full audit |
| `adversarial_review_v3.1_post_fix_audit.md` | **REJECT** | Post Phase 0–5 fixes |
| `adversarial_review_v3.0_full_audit.md` | **REJECT** | Initial brutal audit (38 issues) |
| `council_round7_v3.0_verification.md` | 7-fix sample APPROVE | Not full ship sign-off |
| `adversarial_review_v2.7.md` | REJECT | Pre-v3.0 |
| `council_round5_validation.md` | Conditional | Pre-deployment review |
| `council_round6_plan_review.md` | REJECT plan | Fix plan review |

**Production bar:** `tests/run_all_gates.py --require-live` exits 0 on deployment server with all services running.
