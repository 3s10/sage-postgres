# NapMem Deployment Runbook

Everything built through Phase 4 is code-complete, tested (93 passing), and pushed.
This runbook is the ordered checklist for turning the remaining pieces ON.
Each step says where it runs, what it does, how to verify, and how to roll back.

**State as of 2026-07-21 (commit `3144878` + post-R3 hardening; Round 3 merged #33–#48):**

| Piece | Code | Deployed | Active |
|---|---|---|---|
| Phase 1 (hybrid search, budgeted prefetch, floor 0.30) | ✅ | ✅ both agents + server | ✅ |
| Phase 2a (episodic dual-write) | ✅ | ✅ both agents | ✅ dual-write on |
| Round 3 server fixes (R3-R/S/P) | ✅ | **run deploy** | pending restart |
| Phase 2b (worker) | ✅ | code on host | ❌ **gated on Step 3 spike** |
| Phase 2c (retire blobs) | ✅ (flags) | ✅ | ❌ off (Step 5) |
| Phase 3 (tracks + profile doc) | ✅ | ✅ server endpoints + migrations 10/11 live | ❌ worker-driven (follows Step 4) |
| Phase 4 (tools) | ✅ | ✅ in both agents' provider | ❌ `SAGE_TOOL_TIER=off` (Step 7) |

**→ Resume at Step 3 (extraction spike).** Re-deploy server + reinstall agents after pulling post-R3 hardening.

> **Blockers CLEARED 2026-07-19:** C1–C3 and all P1/security findings are merged
> (PRs #14, #17, #19, #20, #21, #22 — see `JUNIOR_DEV_TASKS.md`) and deployed to
> the SAGE host + both agents. Migrations 09–13 applied; `list_profile_ids()`
> live; conversation ensure + `hermes_session_id` live; nginx `X-Forwarded-For`
> confirmed. **Step 4's only remaining gate is the Step 3 extraction spike.**

---

## Step 1 — Deploy server + migrations 10/11  (SAGE host, ~2 min)

```bash
cd /home/<USER>/sage-postgres && bash scripts/deploy_sage_host.sh
```

Applies `10_records.sql` + `11_tracks.sql` (and re-applies 09, idempotent), restarts
`sage-mcp.service`, checks health. **Schema before restart is mandatory** — the new
server code references `facts.status`.

Verify: `curl -s http://127.0.0.1:8744/health` → healthy; existing agents unaffected
(new columns default sensibly; `status='active'` filter matches everything).

Rollback: `git checkout <prev-sha> && systemctl --user restart sage-mcp.service`
(columns/tables are inert without the new code).

## Step 2 — Roll Phase 2a clients  (each agent host, ~1 min each)

Windows (Tristen-Mini): `& "C:\Users\tristen\source\repos\sage-postgres\client\hermes\memory_provider\install_memory_provider.ps1"` (pull the repo first).
Linux: `cd /home/<USER>/sage-postgres && bash client/hermes/install_connector.sh`.

Effect: every turn now ALSO writes user+assistant messages to the episodic store
(dual-write; legacy blobs continue — no retrieval cliff). Prefetch gains
session-scoped recency once a conversation exists.

Verify (SAGE host):
```sql
-- via psql "$SAGE_SCHEMA_DSN"; expect fresh rows after a few agent turns
SELECT count(*), max(created_at) FROM messages WHERE created_at > NOW() - INTERVAL '1 hour';
```

Rollback: reinstall from commit `1c9dcd0`.

## Step 3 — Extraction spike gate  (SAGE host + a human, ~30 min)

**Blocks the worker. Do not skip.**

```bash
cd /home/<USER>/sage-postgres
PYTHONPATH=src .venv/bin/python scripts/extraction_spike.py \
    --profile <profile-uuid> --turns 50 --out spike_results.json
```

(Needs `SAGE_LLM_URL` + `SAGE_LLM_MODEL` in the environment/.env — point at
Lemonade's OpenAI-compatible endpoint. Profile uuids: `psql "$SAGE_SCHEMA_DSN" -c "SELECT id, display_name FROM profiles;"` — adjust the name column to the actual schema.)

Score each record in `spike_results.json` 1–5 (correct type? not over-generalized?
provenance plausible?). **PASS: ≥85% score ≥4.** Record PASS/FAIL + date in
`docs/napmem/baseline.md`. If FAIL: tune `EXTRACTION_SYSTEM` in
`src/sage_consolidate.py` (or try a bigger Lemonade model) and re-run.

## Step 4 — Enable the worker  (SAGE host, after Step 3 PASS)

First, one supervised cycle against ONE profile:
```bash
PYTHONPATH=src SAGE_CONSOLIDATE_INTERVAL=0 .venv/bin/python -m sage_consolidate --once --profile <uuid>
```
Inspect: `SELECT fact_type, text, source_message_ids FROM facts WHERE source='consolidator' ORDER BY created_at DESC LIMIT 20;` — typed, compact, provenance-linked.
Kill-safety check: run again — duplicates must reconcile to `skip`.

Then install the timer:
```bash
cp config/sage-consolidate.service config/sage-consolidate.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now sage-consolidate.timer
journalctl --user -u sage-consolidate.service -f   # watch the first cycles
```

Ensure `.env` contains `SAGE_LLM_URL` and `SAGE_LLM_MODEL` (the unit reads it).

Rollback: `systemctl --user disable --now sage-consolidate.timer`. Nothing else
needed — extracted facts are valid facts.

## Step 5 — Phase 2c: retire turn blobs  (after ~1 week of clean worker cycles)

Gate: `results.md` shows sane worker ratios AND retrieval quality holding
(`eval_retrieval.py` ≥ Phase 1 numbers).

1. Each agent's `~/.hermes/sage.env`: add `SAGE_LEGACY_TURN_FACTS=off`
2. SAGE host `.env`: add `SAGE_EXCLUDE_LEGACY=on`, then `systemctl --user restart sage-mcp.service`

Verify weekly: `SELECT count(*) FROM facts WHERE fact_type='agent_memory' AND created_at > NOW() - INTERVAL '7 days';` → **0** (was 418/week at baseline).

Rollback: flip both flags back. Instant.

## Step 6 — Phase 3 upper layers  (automatic — verify only)

The worker builds tracks after 20 new records and the profile doc after 50.
Once `SELECT count(*) FROM topic_tracks;` > 0 and `SELECT length(profile_doc) FROM profiles;` > 0:
- Agents automatically prepend "## User Profile" to prefetch (TTL 10 min cache).
- Sanity-read the profile doc — it goes into EVERY prompt: `curl` `/api/v1/profile/doc` or just ask an agent "what do you know about me?".

If the doc reads wrong: fix `PROFILE_SYSTEM` in `sage_consolidate.py`, clear
`UPDATE profiles SET profile_doc='';`, and let the next threshold refresh rebuild it.

## Step 7 — Phase 4 tools  (per agent, opt-in, only for capable models)

Only for agents backed by frontier/large models (paper: untrained small models
with tools score WORSE than passive — 48.4 vs 54.1):

1. Agent's `~/.hermes/sage.env`: `SAGE_TOOL_TIER=full`
2. Restart that agent's session/gateway.
3. Acceptance before enabling any further agent:
   - a cross-session question not in prefetched context → answered via tools;
   - 10 no-memory questions (math, code) → ≤2 spurious memory tool calls.

Hermes dispatch contract is `handle_tool_call(name, arguments)` (verified Phase 0).
Rollback: remove the env line. Instant, per-agent.

## Step 8 — Phase 5 verification  (any host with repo + venv)

After each step above (and finally after 2c has run a week):
```bash
# retrieval quality vs frozen baseline (floor mirrors production, 0.30)
.venv/Scripts/python scripts/eval_retrieval.py --base-url <url> --api-key <key> --out docs/napmem/phaseN-retrieval.json
# latency
.venv/Scripts/python scripts/bench_memory.py --mode prefetch --iterations 100
# storage/composition (SAGE host; note RLS — must use SAGE_SCHEMA_DSN)
psql "$SAGE_SCHEMA_DSN" -f scripts/report_storage.sql
```
Append everything to `docs/napmem/results.md`; final verdict per `phase5_verification.md`.

Expected wins to look for: the 7 remaining golden failures flipping (4 noise-burial +
2 missing-fact + 1 event-vs-preference — all Phase 2 mechanisms), `agent_memory`
growth → 0, storage growth rate down ≥30%.

---

## Security ops — API key storage (R3-S4)

**Risk:** `~/.hermes/sage.env` holds `SAGE_API_KEY` in plaintext (mode 600). Any process
running as the user, or backup tooling with read access, gets full profile memory R/W.

**Minimum mitigations today:**

1. `chmod 600 ~/.hermes/sage.env` (install scripts enforce this).
2. Do not commit or sync `sage.env` to cloud drives.
3. Separate API keys per agent profile (already the model).

**Future hardening (not implemented):**

- OS keychain / Credential Manager integration in the provider install path.
- Short-lived tokens minted by a bootstrap step (requires server-side token endpoint).

**Verify:**

```bash
# Linux agent host
stat -c '%a %n' ~/.hermes/sage.env   # expect 600
grep SAGE_API_KEY ~/.hermes/sage.env # must exist for provider to work
```

**Definition of fixed (future code PR):** provider reads key from keychain env var
`SAGE_API_KEY_REF` instead of file; file-based path deprecated with migration note.

---

## Quick reference: all flags & env

| Var | Where | Default | Meaning |
|---|---|---|---|
| `SAGE_VERIFY_STORE_EMBEDDINGS` | server `.env` | **on when `SAGE_ENV=production`** | reject client vectors that don't match server MiniLM (set `off` to disable) |
| `SAGE_REEMBED_ON_STORE` | server `.env` | off | server re-embeds all stores (ignores client vector) |
| `SAGE_EXCLUDE_LEGACY` | server `.env` | **on** | drop `agent_memory` from default search (2c) |
| `SAGE_LEGACY_TURN_FACTS` | agent `sage.env` | **off** | dual-write turn blobs (opt-in rollback only) |
| `SAGE_TOOL_TIER` | agent `sage.env` | off | `full` = expose the 4 memory tools |
| `SAGE_LLM_URL` / `SAGE_LLM_MODEL` | host `.env` | — | worker's Lemonade endpoint |
| `SAGE_LLM_ALLOW_REMOTE` | host `.env` | unset | `1` disables local-only LLM guard (**logs WARNING once**) |
| `SAGE_CONSOLIDATE_INTERVAL` | worker env | 300 | loop seconds; `--once` for cron/timer |
| `SAGE_RECALL_FLOOR` | server `.env` | 0.30 | observational only — what counts as a *usable* hit in telemetry; never filters results (R7-C2) |

## Step 9 — Post-R7 verification (any host with repo + venv)

Run after PRs #49–#53 land. Each check maps to one PR.

```bash
export PYTHONPATH=src

# C1 — the context budget is enforced server-side, not just by the Python client
curl -sS -X POST http://127.0.0.1:8744/api/v1/memory/context \
  -H "Authorization: Bearer $SAGE_API_KEY" -H 'Content-Type: application/json' \
  -d "{\"embedding\": $(python -c 'print([0.1]*384)'), \"budget_chars\": 200}" \
  | python -c "import json,sys; d=json.load(sys.stdin); \
      assert d['budget']['used_chars'] <= 200, d['budget']; \
      assert set(d) >= {'profile','topics','facts','messages','budget'}, list(d); \
      print('C1 OK', d['budget'])"

# C2 — retrieval emits a recall line, and the aggregator parses it
journalctl -u sage --since "10 minutes ago" | grep -c "recall endpoint=" # >= 1
journalctl -u sage --since "1 hour ago" | python scripts/report_recall.py

# C3 — inspector renders, with security headers, and escapes stored markup
curl -sS -D/tmp/h -o /tmp/sage.html -H "Authorization: Bearer $SAGE_API_KEY" \
  http://127.0.0.1:8744/api/v1/inspect
grep -qi "default-src 'none'" /tmp/h && echo "C3 CSP OK"
grep -c '<script>' /tmp/sage.html   # must be 0

# C4 — skill export dry run (writes nothing)
python scripts/export_skills.py --profile "$PROFILE_ID"

# C5 — retrieval module imports with no environment at all
env -u SAGE_DSN -u SAGE_ENV PYTHONPATH=src python -c \
  "import sage_retrieval; print('C5 OK', sage_retrieval.RRF_K)"
```

**Expected:** `C1 OK`, at least one recall line, `C3 CSP OK` with zero raw `<script>`, a dry-run
plan from C4, and `C5 OK 60`.

If C1 fails with a `KeyError: 'budget'`, the server is still running pre-#49 code — check the
deploy actually restarted the unit.
