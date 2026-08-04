# Skills Phase S0 — Baseline (pre-registered)

**Status:** Pre-registered rubric — score **after** running `scripts/run_skills_s0.py`  
**Date registered:** 2026-08-04  
**Repo:** `3s10/sage-postgres`  
**Gate:** Do **not** start S1 unless all six criteria in §7 pass (see `docs/skills/PRD.md`).

> Scoring thresholds below were committed **before** any exporter output was generated.
> Editing thresholds after seeing results invalidates the comparison.

---

## 7.0 Scoring rubric (fixed 1–5)

| Score | Meaning |
|:---|:---|
| 5 | I would follow these steps as written, in this order, with no edits |
| 4 | Useful; needs at most a wording tweak |
| 3 | Right subject, wrong content or order — would need rewriting |
| 2 | A list of related assertions, not a procedure |
| 1 | Incoherent or wrong |

**Keep threshold:** score ≥ **4**  
**Score blind:** interleave proposals with negative controls (C1 shuffled, C2 recency); strip origin markers before scoring.

---

## 7.1 Volume (pass/fail)

| Metric | Threshold | Result |
|:---|:---|:---|
| Proposed skills scoring ≥ 4 | ≥ **3** | _pending_ |
| Total proposed (denominator) | ≤ **12** | _pending_ |

If denominator > 12 and only 3 pass, that is a **stop** (7.5% hit rate + review burden).

---

## 7.2 Coherence (pass/fail)

| Metric | Threshold | Result |
|:---|:---|:---|
| At least one score of **5** | ≥ **1** skill | _pending_ |

---

## 7.3 Structural gap (pass/fail)

For each skill scoring **3**, record the single fix from:
`ordering` · `selection` · `wording` · `missing-step` · `nothing-would`

**Pass requires:** `wording` is **not** the modal near-miss cause.

| Skill | Score | Near-miss cause |
|:---|:---|:---|
| _fill after blind scoring_ | | |

---

## 7.4 Re-derivation evidence (pass/fail)

≥ **3** distinct occasions in the last **30 days** where a procedure was re-derived across sessions, each cited by `message_id`.

| # | message_id | session / date | What was re-derived |
|:---|:---|:---|:---|
| 1 | | | |
| 2 | | | |
| 3 | | | |

---

## 7.5 Negative control (pass/fail)

For each proposed skill, score three orderings blind:

- **P** — exporter proposal (instruction order from topic track)
- **C1** — same records, shuffled order
- **C2** — same records, `created_at` ascending

**Pass:** mean score(P) ≥ mean score(C1) + **1.0** AND mean score(P) ≥ mean score(C2) + **1.0**

| Variant | Mean score | Notes |
|:---|:---|:---|
| P (proposal) | _pending_ | |
| C1 (shuffled) | _pending_ | |
| C2 (recency) | _pending_ | |

If C2 ties P → ship recency sort in `export_skills.py` and **close** skills project.

---

## 7.6 Cost (pass/fail)

Projected steady-state extraction cost ≤ **25,000 tokens/day** at current conversation volume.

| Metric | Value |
|:---|:---|
| Tokens this S0 run | _pending_ |
| Tracks processed | _pending_ |
| Daily volume estimate | _pending_ |
| Projected tokens/day | _pending_ |

---

## Go / no-go

| Criterion | Pass? |
|:---|:---|
| 7.1 Volume | _pending_ |
| 7.2 Coherence | _pending_ |
| 7.3 Structural gap | _pending_ |
| 7.4 Re-derivation | _pending_ |
| 7.5 Negative control | _pending_ |
| 7.6 Cost | _pending_ |

**Decision:** _pending_ — if any fail, record finding in `reviews/tencent_agent_memory_comparison.md` and close project.

---

## Scoring worksheet (blind)

Use `scripts/run_skills_s0.py --profile <uuid> --json out/s0.json` then fill scores here without looking at variant labels until done.

| ID | Title (blind label only) | Score 1–5 | Notes |
|:---|:---|:---|:---|
| | | | |
