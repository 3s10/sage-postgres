## Summary

Documentation only. The R7 onboarding pack — a merge checklist and a from-scratch guide, matching the existing `JUNIOR_DEV_TASKS_R*` / `JUNIOR_DEV_FULL_GUIDE_R*` convention.

## Why

PRs #49–#53 each explain their own change. Nothing explains the set: the merge order, what the layers *are*, or which parts are load-bearing versus incidental. A new developer reading #49 in isolation cannot tell whether `budget_chars: 8000` was reasoned or arbitrary.

## What's in it

### `JUNIOR_DEV_TASKS_R7.md` — the checklist

Ordered merge table for all nine PRs, plus the four places order actually matters:

1. **#54 first** — it explains why the rest exist
2. **#57 before #49 and #51** — hard dependency; without its grant they show 4 and 2 integration failures
3. **#53 last of the code PRs** — #49 and #50 both edit the region it moves; the other order means resolving the same conflict twice
4. **#55 after all code** — it documents endpoints that don't exist until #49–#51 land

It also summarises **R7-S1 (#57), a P0 that is live on `main` right now**: the profile doc has never been readable or writable by the application role, and the failure is silent.

Expected test totals per branch, so "did I break something?" has an answer.

**Records the verification status precisely.** Every branch has now been run against a live PostgreSQL with zero skips, and the guide carries measured per-branch totals for both the no-DB and live-DB runs, plus the one-minute container setup. It also says exactly what is *still* unverified — the `gate_*` shell tests (pgaudit, PITR, TLS all need infrastructure a bare container lacks) and the worker against a real LLM.

### `JUNIOR_DEV_FULL_GUIDE_R7.md` — the deep guide

Starts with the four-layer mental model, because none of R7 makes sense without it, then one section per change covering what was wrong, how to rebuild it, the decisions worth understanding, and how to debug it.

The parts I'd most want a reviewer to check:

- **§1** — why messages yield to the budget first, why whole items rather than partial ones (a truncated fact isn't less information, it's *wrong* information), why characters not tokens
- **§2** — why keyword-only hits count as usable but not as scores, and why `na ≠ 0.0`. Plus the trap: change the log format without the regex and **you get empty reports, not an error**
- **§3** — the XSS section, and why access isn't a `?key=` parameter
- **§4** — that #52 is an experiment and **closing it is a valid outcome**
- **§6** — the `conftest.py` fixture trap: `client` doesn't skip on its own, only `auth_headers` carries the guard, so an integration test needing only `client` must still take `auth_headers`
- **§7** — house style: docstrings explain *why*, `ponytail:` comments name their ceiling and upgrade condition, flags read per call, issue IDs in the code

## Files changed

| File | Change |
|---|---|
| `docs/napmem/JUNIOR_DEV_TASKS_R7.md` | **New** — merge checklist |
| `docs/napmem/JUNIOR_DEV_FULL_GUIDE_R7.md` | **New** — from-scratch guide |

No code. No behaviour change.

## How to verify (junior dev)

Genuinely: hand `JUNIOR_DEV_FULL_GUIDE_R7.md` to someone who hasn't seen SAGE and ask them to explain, without reading the source, why `/memory/context` drops messages before facts. If they can't, §1 needs work.

Mechanically:

```bash
git checkout docs/junior-dev-guide-r7
```

Check every relative link resolves and every PR number matches an open PR.

## Definition of done

- [ ] All eight PRs listed with correct numbers and branches
- [ ] Merge-order constraints stated with reasons, not just an ordering
- [ ] Expected test totals match what each branch actually produces
- [ ] The "not verified against a live DB" caveat is explicit, not buried
- [ ] #52's experimental status and close-is-fine outcome stated
- [ ] Every relative link resolves

## Merge order

Last. It references all seven other PRs by number.
