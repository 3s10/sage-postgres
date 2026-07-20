# NapMem Round 2 — Junior Developer Guide

**Repo:** [3s10/sage-postgres](https://github.com/3s10/sage-postgres)  
**Audit:** 2026-07-19 @ `97c9a99` (post-remediation adversarial review)  
**Status:** **9 open PRs** — merge in order below

> Round 1 fixes (issues #8–#13) are **done**. This guide covers **Round 2** only.  
> Formal checklist: [`FIX_PLAN_R2.md`](FIX_PLAN_R2.md)

---

## What you are fixing

Round 1 made NapMem code-complete. Round 2 closes gaps found when auditing **fresh installs** and **edge-case robustness**:

| ID | One-line summary |
|---|---|
| R-S1/R-S2 | `sage_app` missing grants on new NapMem tables + profile_doc |
| R-S3 | Stats endpoint leaked whole-database size |
| R-S4 | Tool errors exposed internal exception text |
| R-S5 | Worker could send episodic text to a public LLM URL |
| R-R1 | Prefetch path didn't reject zero embeddings |
| R-R2 | Message `reasoning` field had no size cap |
| R-R3/R-R4 | Worker created duplicates on LLM outage; wrong Phase 3 counters |
| R-E1 | Hybrid search parsed FTS query twice |
| R-R5 | Prefetch failures were invisible in logs |

---

## Merge order (do not skip)

| Step | PR | What it fixes |
|---|---|---|
| 1 | [#23](https://github.com/3s10/sage-postgres/pull/23) | Schema grants (**deploy this on prod**) |
| 2 | [#24](https://github.com/3s10/sage-postgres/pull/24) | Stats scoped to profile |
| 3 | [#25](https://github.com/3s10/sage-postgres/pull/25) | Tool error sanitization |
| 4 | [#26](https://github.com/3s10/sage-postgres/pull/26) | LLM URL guard |
| 5 | [#27](https://github.com/3s10/sage-postgres/pull/27) | Embedding validation parity |
| 6 | [#28](https://github.com/3s10/sage-postgres/pull/28) | Reasoning size cap |
| 7 | [#29](https://github.com/3s10/sage-postgres/pull/29) | Worker defer + counters |
| 8 | [#30](https://github.com/3s10/sage-postgres/pull/30) | Hybrid FTS perf |
| 9 | [#31](https://github.com/3s10/sage-postgres/pull/31) | Prefetch WARNING logs |

PR #23 is **blocking** — without it, worker and profile doc endpoints fail on fresh databases.

---

## Dev setup (same as Round 1)

```bash
git clone https://github.com/3s10/sage-postgres.git
cd sage-postgres
pip install -r src/requirements-server.txt -r src/requirements-migrate.txt
pip install pytest pytest-asyncio httpx
```

### Test without database

```powershell
$env:PYTHONPATH = "src"
python -m pytest tests/test_consolidate_unit.py tests/test_tools_and_profile.py tests/test_sage_llm.py -q
```

### Test with database

```bash
bash schema/deploy_schema.sh "postgresql://postgres:postgres@localhost/sage_dev"
export SAGE_DSN=postgresql://sage_app:app@localhost/sage_dev
export SAGE_TEST_DSN=$SAGE_DSN
PYTHONPATH=src pytest tests/test_hybrid_search.py tests/test_stats_endpoint.py tests/test_server_security.py -q
```

---

## Task walkthrough — PR #23 (most important)

### What's wrong

Migrations 10–11 create tables **after** `07_roles.sql` runs. No follow-up GRANT exists.

### Files

- `schema/14_napmem_grants.sql` (new)
- `schema/deploy_schema.sh` (add file to list)
- `tests/gate_01_schema_verify.py` (verify when connected as sage_app)

### Verify before merge (on a fix branch)

```bash
git checkout fix/napmem-schema-grants
bash schema/deploy_schema.sh "postgresql://postgres:postgres@localhost/sage_test"
psql "postgresql://sage_app:app@localhost/sage_test" -c "SELECT 1 FROM consolidation_state LIMIT 1"
# Must NOT say permission denied
```

### Done when

- [ ] Fresh deploy works with `sage_app` DSN
- [ ] `SELECT api_key_hash FROM profiles` still fails for `sage_app`
- [ ] Gate 01 passes

Full step-by-step: [`pr-r-s1-schema-grants.md`](pr-r-s1-schema-grants.md)

---

## After all PRs merge

```bash
# On production host — apply new migration
bash schema/deploy_schema.sh "$SAGE_SCHEMA_DSN"   # or apply 14_napmem_grants.sql only

python tests/run_all_gates.py --require-live
PYTHONPATH=src pytest tests/test_consolidate_unit.py tests/test_hybrid_search.py -q
```

Then continue RUNBOOK Step 3 (extraction spike).

---

## Related docs

| Doc | Purpose |
|---|---|
| [`FIX_PLAN_R2.md`](FIX_PLAN_R2.md) | Verify/fix/test per ID |
| [`ADVERSARIAL_REVIEW_R2.md`](ADVERSARIAL_REVIEW_R2.md) | Full findings with examples |
| [`JUNIOR_DEV_TASKS_R2.md`](JUNIOR_DEV_TASKS_R2.md) | PR checklist |
| [`SECURITY_REVIEW.md`](SECURITY_REVIEW.md) | Security sign-off (Round 2 section) |

**Questions?** Comment on the linked PR or open a GitHub issue with label `napmem`.
