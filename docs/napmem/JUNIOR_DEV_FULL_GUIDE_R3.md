# NapMem Round 3 — Junior Developer Guide

**Repo:** [3s10/sage-postgres](https://github.com/3s10/sage-postgres)  
**Audit:** 2026-07-20 @ `fd14363` (post-Round 2 adversarial review)  
**Status:** **15 open PRs** (#33–#47) + doc pack #48 — merge in order in [`FIX_PLAN_R3.md`](FIX_PLAN_R3.md)

> Round 1 (#8–#13) and Round 2 (#23–#32) are **merged**. This guide is Round 3 only.

---

## What you are fixing

| ID | One-line summary |
|---|---|
| R3-R1 | Malformed worker reconcile verdicts created duplicates |
| R3-R2 | Mid-batch defer committed partial stores |
| R3-R3 | Episodic sync failures invisible (DEBUG only) |
| R3-R4 | `get_messages` relied on RLS alone |
| R3-S1 | Memory prefetch lacked untrusted-data framing |
| R3-S2 | Client could store manipulated embeddings |
| R3-S3 | `api_key_hash` crosses app boundary (documented ceiling) |
| R3-S4 | Plaintext keys in `sage.env` (ops doc) |
| R3-S5 | XFF honored from any loopback peer |
| R3-S6 | `SAGE_LLM_ALLOW_REMOTE=1` silent footgun |
| R3-P1 | Legacy turn-blob dual-write noisy, no operator WARNING |
| R3-P2 | Worker held lock during slow LLM extraction |
| R3-P3 | In-memory rate limits (documented ceiling) |
| R3-P4 | `batch_store` held one 100-fact transaction |
| R3-P5 | Stats omitted embedding + attachment bytes |

---

## Dev setup

```powershell
git clone https://github.com/3s10/sage-postgres.git
cd sage-postgres
pip install -r src/requirements-server.txt
pip install pytest pytest-asyncio httpx
$env:PYTHONPATH = "src"
```

### No database (most Round 3 unit tests)

```powershell
python -m pytest tests/test_consolidate_unit.py tests/test_sync_turn.py tests/test_prefetch_budget.py tests/test_store_embedding_guard.py tests/test_client_ip.py tests/test_sage_llm.py tests/test_batch_store_chunking.py -q
```

### With database

```bash
export SAGE_TEST_DSN=postgresql://sage_app:app@localhost/sage_dev
export SAGE_SCHEMA_DSN=postgresql://postgres:postgres@localhost/sage_dev
PYTHONPATH=src pytest tests/test_tenant_http_isolation.py tests/test_stats_endpoint.py -q
```

---

## How to work one PR

1. `git fetch origin && git checkout <branch-from-FIX_PLAN_R3>`
2. Read the matching `docs/napmem/pr-r3-*.md` file
3. Run the **Verify** commands from that file
4. Run the **Test** command — all green before review
5. Check **Definition of done** boxes in the PR body

---

## Deploy notes (after code PRs merge)

| Host | Action |
|---|---|
| SAGE server | `systemctl --user restart sage-mcp.service` |
| Each agent | Re-run `install_memory_provider.ps1` or `install_connector.sh` |
| Optional | `SAGE_VERIFY_STORE_EMBEDDINGS=on` in server `.env` |

Checklist: [`JUNIOR_DEV_TASKS_R3.md`](JUNIOR_DEV_TASKS_R3.md)
