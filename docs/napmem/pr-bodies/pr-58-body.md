## Summary

Documentation only. PRD + phased PLAN for **procedural memory ("Skills")** — the one capability gap the [Tencent comparison](reviews/tencent_agent_memory_comparison.md) found (§4.1).

**Gated on Phase S0 with explicit kill criteria. This PRD is written to be abandonable.**

## Why

All four SAGE record types — `fact`, `event`, `preference`, `instruction` — are **declarative**. They record what is true; none captures *how to do a thing*. Procedural knowledge either scatters across individual `instruction` records that surface one at a time by cosine similarity, or is lost and re-derived next session.

PR #52 shipped `scripts/export_skills.py` as an experiment with a decision still pending. This turns that decision into a structured one.

## The part that shaped everything else

**A skill is not a fact.** A wrong fact makes the agent *say* something wrong. A wrong skill makes it *do* something wrong.

SAGE already labels all stored memory `stored_untrusted`, and the R7-C3 inspector escapes every rendered value precisely because stored text is attacker-influencable. Skills take that same untrusted text and promote it into the position of instructions. That's a prompt-injection amplifier, and it drives three non-negotiables:

1. **No automated path to activation.** The worker may only write `status='draft'`. No confidence threshold, no auto-approve. Enforced as a **database constraint** (`status <> 'active' OR reviewed_by IS NOT NULL`), not a convention — same instinct that puts tenant isolation in RLS rather than app code.
2. **The LLM selects and orders record ids; it never authors step text.** Step text is copied from the cited `instruction` record by code, and a validator rejects any step whose text doesn't match its citation. That makes "the model invented a step" structurally impossible rather than prompt-dependent.
3. **Versioned and revocable** — `supersedes`, `retired`, mirroring how `facts` uses `superseded_by`.

## Kill criteria (PRD §7)

S1 doesn't start unless all four hold:

1. The existing exporter proposes ≥ 3 skills a human would keep
2. At least one reads as a coherent ordered procedure, not a bag of assertions
3. The gap to "useful" is **structural** (ordering, review, selective delivery) — if a better prompt fixes it, fix the prompt and stop
4. There's a findable instance of a procedure actually being re-derived across sessions

If (1) or (2) fails, the conclusion is *"instruction records are too fragmented to project into skills without an LLM authoring pass"* — which non-negotiable #2 forbids. Record it and close.

## Plan shape

| Phase | Name | Risk | Est. |
|---|---|---|---|
| **S0** | Measure & decide (read-only) | None | 0.5–1 d |
| S1 | Store + lifecycle | Low | 1–2 d |
| S2 | Extraction, drafts only | Medium | 3–4 d |
| S3 | Review path (CLI) | Low | 1–2 d |
| S4 | Delivery, ships dark | Medium | 2–3 d |
| S5 | Verify vs S0 | Low | 1 d |

**S3 before S4 is a hard ordering, not a preference.** Building delivery first creates a window where the only skills that exist are unreviewed ones — and "just testing it end to end" is exactly how non-negotiable #1 gets violated.

Both flags (`SAGE_SKILL_EXTRACT`, `SAGE_SKILL_TIER`) default `off`; every rollback is a flag flip; no phase deletes data.

## Two design choices worth reviewing

**Delivery via `/memory/context`, not a file drop.** `client/hermes/plugin.yaml` declares skills statically as a file list, so a dropped file needs an agent restart. Delivering skills as a fifth budgeted layer (between `topics` and `facts`) reuses R7-C1: no restart, and anything that doesn't fit lands in `budget.dropped` instead of silently vanishing. Flagged as an assumption to verify before S4.

**Review is a CLI, not the R7-C3 inspector.** The inspector is deliberately read-only under `default-src 'none'`. Adding mutation means adding CSRF protection, a session model and form handling to a page whose safety currently rests on having none of those.

## Metrics with teeth

Trigger **precision (≥0.80) is weighted above recall (≥0.60)** — a skill firing on an irrelevant turn costs context and can mislead; one that fails to fire leaves the agent where it is today. And *"unreviewed skills delivered"* is a **binary invariant, not a rate**: any non-zero value is a P0.

The labelled 60-turn trigger set gets built in S0, before anyone has an opinion to defend.

## Files changed

| File | Change |
|---|---|
| `docs/skills/PRD.md` | **New** — five Ws, goals, non-goals, risks, kill criteria, design sketch, open questions |
| `docs/skills/PLAN.md` | **New** — S0–S5, dependency graph, per-phase acceptance, rollback, effort |
| `docs/napmem/pr-bodies/pr-58-body.md` | **New** — this body |

No code. No behaviour change.

## How to verify (junior dev)

```bash
git checkout docs/skills-prd
```

Read `docs/skills/PRD.md` §2 first — if the reasoning there doesn't hold up, the rest of the document is wrong. Then check that every §5 metric has a stated measurement method and that every §6 risk maps to a phase acceptance criterion in `PLAN.md`.

The most useful review question: **is S0 genuinely capable of killing this?** If the criteria are written so they'll always pass, they're decoration.

## Definition of done

- [ ] §2's three non-negotiables are each enforced by a specific mechanism, not a promise
- [ ] Every §5 metric has a measurement method and a baseline source
- [ ] Every §6 risk maps to a phase acceptance criterion
- [ ] Kill criteria are falsifiable
- [ ] Every phase rollback is a flag flip with no data loss
- [ ] Open questions (§10) are genuinely open, not rhetorical

## Merge order

Independent — docs only, no conflicts. Merging it commits to nothing; S0 is the only phase that must happen, and it writes no code.
