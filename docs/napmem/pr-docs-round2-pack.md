# Documentation — NapMem Round 2 review pack

This PR adds the **master documentation** for adversarial review Round 2.
Code fixes live in PRs #23–#31 (merge those first or in parallel).

## New documents

| File | Audience | Purpose |
|---|---|---|
| `ADVERSARIAL_REVIEW_R2.md` | Tech lead | Findings with examples |
| `FIX_PLAN_R2.md` | Implementer | verify → fix → test per ID |
| `JUNIOR_DEV_FULL_GUIDE_R2.md` | Junior dev | Primary handoff |
| `JUNIOR_DEV_TASKS_R2.md` | Junior dev | PR checklist |
| `pr-r-*.md` | Reviewer | One page per fix PR |

## Updated documents

- `FIX_PLAN.md`, `JUNIOR_DEV_FULL_GUIDE.md`, `JUNIOR_DEV_TASKS.md` — pointers to Round 2
- `SECURITY_REVIEW.md`, `results.md` — Round 2 status

## Merge order

Docs can merge anytime. **Production deploy requires PR #23** (`14_napmem_grants.sql`).
