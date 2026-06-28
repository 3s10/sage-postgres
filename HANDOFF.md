# SAGE v2.0/v3.0 — Session Handoff
**Date:** 2026-06-28
**Session Owner:** 3s10
**Repo:** github.com/3s10/sage-postgres
**HEAD:** see git — Council Round 7 verified **7 sampled fixes only** (not full v3.0 closure)

---

## What This Session Accomplished

### 1. LLM Council Backend Fix
- Fixed `OLLAMA_API_URL` in `~/Desktop/llm-council/backend/ollama.py`
- Correct URL: `https://api.ollama.com/v1/chat/completions`
- Backend now responds in ~7s per member

### 2. PRD Review Loop — 15 Rounds to Approval
- PRD v2.3 → v2.7 iterated through 15 council rounds
- Key finding: `SET LOCAL app.current_profile_id = $1` is invalid SQL
- Fix: `SELECT set_config('app.current_profile_id', $1, true)` (Council Round 13)
- PRD v2.7 approved unanimously

### 3. Code Review Loop — 7 Rounds to Approval
- Council Round 1: models refused without inline code
- Council Round 2: 5 issues found (2 critical, 3 moderate) — all fixed
- Council Round 3: 2 timeouts, 1 false positive
- Council Round 4: 3 real issues found — all fixed (feedback indexes, comment syntax)
- Council Round 5: unanimous approval of Round 4 fixes
- Council Round 6 (v3.0): models demanded inline code again
- Council Round 7 (v3.0): **APPROVE of 7 sampled fixes** — see `reviews/council_round7_v3.0_verification.md` for unverified items

### 4. Critical Fixes Applied
| Issue | Fix |
|:---|:---|
| Composite FKs on edges/messages/attachments | `schema/02_graph.sql`, `schema/04_episodic.sql` |
| SHA-256 advisory locks | `src/sage_migrate.py` |
| `set_config(..., true)` replaces `SET LOCAL` | `src/sage_mcp_server.py` |
| Feedback migration completeness | `src/sage_migrate.py` |
| `sage_migrator` role + tenant-scoped writes | `src/sage_migrate.py` |
| `sqlite3.Row.get()` replaced | `src/hermes_ingest.py` |
| Attachment FK requires `message_id` | `src/sage_mcp_server.py` |
| `conversations.updated_at` added | `schema/04_episodic.sql` |
| API returns `distance` not `similarity` | `src/sage_mcp_server.py` |
| README pgvector claim removed | `README.md` |
| `verify_schema.sql` created | `schema/verify_schema.sql` |

### 5. Documentation
- `README.md` — complete v2.0 quick start
- `ROADMAP.md` — full handoff with 5 phases
- `docs/TECHNICAL_SPECIFICATION.md` — zero-assumption reference (516 lines)
- `docs/MIGRATION.md` — v1.0 → v2.0 migration guide
- `reviews/council_round7_v3.0_verification.md` — council approval record

---

## The LLM Council Loop (Documented for Reuse)

### Configuration
```python
COUNCIL_MODELS = [
    "kimi-k2.7-code",      # Lazy correctness / Ponytail perspective
    "glm-5.2",             # Types/invariants / Pocock perspective  
    "qwen3-coder:480b",    # Deep analysis / Karpathy perspective
]
```

### Round Protocol

```python
# 1. Build focused prompt with INLINE code snippets
PROMPT = """
Review these specific code sections. APPROVE or list exact issues with file:line.

[Inline code snippets here — never rely on models reading files]
"""

# 2. Run Stage 1 (collect responses)
responses = await stage1_collect_responses(PROMPT)

# 3. Run Stage 2 (rankings)
rankings = await stage2_collect_rankings(PROMPT, responses)

# 4. Run Stage 3 (chairman synthesis)
final = await stage3_synthesize_final(PROMPT, responses, rankings)
```

### Timeout Mitigation
- Per-member timeout: ~30s via direct asyncio runner
- If member times out: write handoff.md, continue with remaining members
- Minimum viable council: 2 members (chairman can synthesize)

### Per-Member Handoff Pattern
```
/tmp/handoff_r{N}_{model}.md
# Council Round {N} — {model}
Status: RESPONDED / TIMEOUT
Length: {chars}
## Response:
{full response}
```

### Approval Criteria
- ALL members must independently say "APPROVE"
- OR chairman synthesizes from 2+ members with explicit per-fix verification
- If ANY member finds issues: fix them, commit, re-run council

---

## Remaining Work (Blockers)

### Requires Live PostgreSQL
- [ ] Run `tests/run_all_gates.py` against real database
- [ ] Validate `.npy` embedding migration completeness (C2)
- [ ] Test RLS isolation with `sage_app` vs `sage_migrator` roles (C1)
- [ ] Verify attachment upload with valid message FK (C4)

### Requires CI/CD
- [ ] GitHub Actions workflow for schema deploy + gate 00
- [ ] Pre-commit hooks for Python lint (`ruff`, `mypy`)

### Documentation Gaps
- [ ] MIGRATION.md still describes some flags not in argparse (verify alignment)
- [ ] PRD version unification (v1.3, v2.2, v2.7 referenced interchangeably)

---

## Files Modified in This Session

```
sage-postgres-local/
├── README.md                    # Rewritten v2.0 quick start
├── ROADMAP.md                   # Created: full handoff roadmap
├── .env.example                 # Updated: all SAGE_* variables
├── schema/
│   ├── 00_extensions.sql        # Roles created first
│   ├── 02_graph.sql             # Composite FKs on edges
│   ├── 04_episodic.sql          # Composite FKs + updated_at
│   ├── 05_feedback.sql          # Composite FKs + partial indexes
│   ├── 07_roles.sql             # Grants only (roles in 00)
│   └── verify_schema.sql        # Created
├── src/
│   ├── sage_mcp_server.py       # set_config fix, distance key, message_id param
│   ├── sage_migrate.py            # SHA-256 locks, sage_migrator, embedding import
│   └── hermes_ingest.py         # row_get helper, tenant_transaction
├── tests/                        # Gates 00-09 (unexecuted)
└── reviews/
    ├── adversarial_review_v3.0_full_audit.md   # 38 issues found
    └── council_round7_v3.0_verification.md     # Unanimous approval
```

---

## Restart Instructions

```bash
# Pull latest
cd ~/projects/sage-postgres-local
git pull origin main

# Verify council backend
cd ~/Desktop/llm-council
python3 -c "from backend.council import stage1_collect_responses; print('OK')"

# Start jcodemunch daemon (if not running)
export PATH="$HOME/.local/bin:$PATH"
jcodemunch-mcp index ~/projects/sage-postgres-local

# Next: run gates against live PostgreSQL
# See ROADMAP.md Phase 5
```

---

*Handoff generated by Hermes Agent — Session ended 2026-06-28*
