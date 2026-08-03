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

## Kill criteria (PRD §7) — six, pre-registered, numeric

S1 doesn't start unless all six hold. The rubric and thresholds are **written and committed before the exporter runs** (§7.0), and scoring is **blind to source**:

1. **Volume** — ≥3 proposals score ≥4, out of **at most 12 proposed**. 3-good-out-of-40 is a 7.5% hit rate and a review burden that fails R-8: that's a stop, not a pass. Both numbers get recorded.
2. **Coherence** — ≥1 proposal scores **5** (followable as written, no edits). A ceiling of 4 everywhere means "useful notes", which `instruction` retrieval already gives you.
3. **Structural gap** — for each near-miss, record which single change would fix it from a fixed set. **Pass requires `wording` not be the modal answer** — if it is, fix the prompt and stop.
4. **Real problem** — ≥3 distinct re-derivations in 30 days, **each cited by `message_id`**. Not "I'm sure it happens".
5. **Negative control** — the LLM ordering must beat both a **shuffled** and a **`created_at`** ordering of the same records by ≥1.0 mean points, scored blind. If recency ties it, recency *is* the feature at zero token cost — ship 20 lines and close. If shuffle ties it, these aren't procedures.
6. **Cost** — projected extraction ≤ 25,000 tok/day.

Plus: **S0 is time-boxed to 2 days**, and exceeding the box is itself a failure signal.

#5 is the one most likely to kill this, and it's what makes the rest falsifiable.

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

## Knowing it works, and not paying when it doesn't (PRD §9)

This project spends tokens twice: once in the worker to extract, and again **on every agent turn** to deliver. Delivery is the dangerous one because it recurs. A skills layer that's present but useless is the worst outcome in the document — it costs forever and looks fine.

Four mechanisms, all shipping in the same phase as the thing they measure:

- **§9.1 Fail-closed budget.** `SAGE_SKILL_TOKEN_BUDGET_DAILY` (default 25,000) caps extraction per profile per day, counted on `consolidation_state` **in the same transaction as the work** so it survives restarts. On exceed the stage **stops for the day** — it doesn't skip one track and carry on. There is no configuration where extraction runs unmetered.
- **§9.2 Token accounting.** One flat `key=value` line per stage, same shape as R7-C2's recall telemetry, aggregated by `scripts/report_skills.py` into a per-skill table: activations, est_tok/day, % of turns.
- **§9.4 Failure signatures.** A table of "what the report looks like when it's broken" → what it means → what to do. Ten rows, including the two token-wasters: a skill with **0 activations in 14 days** (retire it) and one firing on **>50% of turns** (trigger too broad).
- **§9.5 Stop rule.** *If 30 days after S4 the promotion rate is <20% or total est_tok/day >50,000 with nothing scoring above 4 — set both flags off and retire the subsystem.* Written down before anyone's invested, because a subsystem that quietly costs tokens forever because nobody scheduled the removal decision is the exact failure this guards against.

Plus **cost gates between phases** (PLAN): G3 blocks S4 until the promotion rate is ≥20% over ≥10 proposals — no paying per-turn delivery costs for content that may all get rejected.

### One honest limitation

**Per-turn usefulness is not measurable.** There's no signal saying "this skill helped here" without labelling every turn, and building a proxy would be inventing a metric to feel measured. §9.3 says so plainly and lists what we measure instead. The summary: we can prove it's *not* working, prove it's *not harming* retrieval, and price it exactly. We cannot prove per-turn benefit, and any claim to have done so should be distrusted.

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
- [ ] Kill criteria are falsifiable, pre-registered, and include a negative control
- [ ] Every failure mode in PLAN has a number attached and a place that number appears
- [ ] Cost is capped fail-closed, and the cap is a *tested* behaviour (S2 acceptance)
- [ ] The stop rule has a date, not just a threshold
- [ ] Every phase rollback is a flag flip with no data loss
- [ ] Open questions (§11) are genuinely open, not rhetorical

## Merge order

Independent — docs only, no conflicts. Merging it commits to nothing; S0 is the only phase that must happen, and it writes no code.
