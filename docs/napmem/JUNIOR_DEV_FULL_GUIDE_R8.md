# R8 Full Guide — Junior Developer

> **Checklist:** [`JUNIOR_DEV_TASKS_R8.md`](JUNIOR_DEV_TASKS_R8.md)  
> **Fix train:** [`FIX_PLAN_R8.md`](FIX_PLAN_R8.md)  
> **Review source:** [`reviews/ADVERSARIAL_REVIEW_R8.md`](../../reviews/ADVERSARIAL_REVIEW_R8.md)

This guide explains the Round 8 security and Hermes-integration fixes so you can
rebuild them from scratch without prior SAGE context.

---

## 0. What SAGE is (30 seconds)

SAGE is a **PostgreSQL memory service** for AI agents. Hermes agents connect over
HTTPS; they never touch Postgres directly.

```
Hermes agent (client)                    SAGE host
┌─────────────────────┐               ┌──────────────────┐
│ memory_provider/    │  HTTPS JSON   │ sage_mcp_server  │
│ __init__.py         │──────────────▶│ (FastAPI)        │
│ - prefetch()        │               │        │         │
│ - sync_turn()       │               │        ▼         │
│ - local MiniLM embed│               │ PostgreSQL+RLS   │
└─────────────────────┘               └──────────────────┘
```

**Four memory layers** (most distilled first):

| Layer | Table(s) | Who writes |
|---|---|---|
| L3 profile doc | `profiles.profile_doc` | consolidation worker |
| L2 topic tracks | `topic_tracks` | worker |
| L1 facts | `facts`, `fact_embeddings_384` | worker + explicit stores |
| L0 messages | `conversations`, `messages` | agent every turn |

---

## 1. R8-S1 — Production startup guards (PR #59)

### Why

Development allows unsafe configs with warnings. Production must **refuse to start**
or **refuse unsafe requests** so one mis-set env var cannot expose all tenants.

### Rebuild steps

**File:** `src/sage_mcp_server.py`

1. After config constants (`SAGE_ENV`, `SAGE_HOST`, `SAGE_PII_POLICY`), define:

```python
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})

def _assert_production_config(*, sage_env=None, pii_policy=None, sage_host=None, verify_store_embeddings=None):
    env = sage_env if sage_env is not None else SAGE_ENV
    if env != "production":
        return
    # raise SystemExit on: PiiPolicy.OFF, verify_store_embeddings=="off", host not in _LOOPBACK_HOSTS

_assert_production_config()  # once at import
```

2. In `memory_context`, after `_validate_search_embedding`:

```python
if SAGE_ENV == "production" and req.budget_chars == 0:
    raise HTTPException(400, detail="budget_chars=0 (uncapped) is not allowed in production")
```

### Tests

`tests/test_production_guards.py` — call `_assert_production_config` with kwargs
(no re-import). One integration test monkeypatches `SAGE_ENV` on live client.

### Debug tips

- Server exits immediately on import → check `SAGE_ENV`, `SAGE_PII_POLICY`, `SAGE_HOST`
- 400 on context with `budget_chars=0` → expected in production; use `8000` default

---

## 2. R8-R1 — Message SQL profile scope (PR #60)

### Why

RLS is the real tenant wall, but HTTP handlers should **also** filter by
`profile_id` from auth. If RLS ever regresses, explicit SQL is the backup.

### Rebuild steps

**File:** `src/sage_mcp_server.py`

In `get_messages`, change message query:

```sql
WHERE m.conversation_id = $1 AND m.profile_id = $2::uuid
```

In `append_message`:

```sql
SELECT id FROM conversations WHERE id = $1 AND profile_id = $2 FOR UPDATE
-- sequence query also adds AND profile_id = $2::uuid
```

`profile_id` always comes from `authenticate(request)` — never from the client body.

### Tests

`tests/test_tenant_http_isolation.py::test_cross_tenant_get_messages_blocked` (needs live DB).

---

## 3. R8-S2 — Store zero embedding guard (PR #61)

### Why

Search/context reject all-zero embeddings (`cosine distance undefined`). Store
did not, so bad vectors could pollute the HNSW index.

### Rebuild steps

In `memory_store` and `memory_batch_store` loop, before `_resolve_store_embedding`:

```python
_validate_search_embedding(req.embedding)  # or fact_req.embedding
```

One function, three call sites (search, context, store).

### Tests

Add to `tests/test_store_embedding_guard.py`:

```python
with pytest.raises(HTTPException):
    _validate_search_embedding([0.0] * 384)
```

---

## 4. R8-H1 — Hermes client hardening (PR #62)

### Why

1. API keys in world-readable `~/.hermes/sage.env` are stolen on shared hosts.
2. Profile doc is model-authored text; it must carry the same untrusted banner as facts.

### Rebuild steps

**File:** `client/hermes/memory_provider/__init__.py`

1. `_check_env_file_permissions()` — on Unix, `st_mode & 0o077` → `RuntimeError`.
   Skip on Windows (`os.name == "nt"`); use `icacls` per install script.

2. Call it at start of `_load_env()`.

3. Constant `_UNTRUSTED_PROFILE_BANNER` — prepend to profile doc block in `prefetch()`.

### Hermes plugin install (recreate end-to-end)

```powershell
# Windows
cd client\hermes\memory_provider
.\install_memory_provider.ps1

# Create credentials (never commit)
notepad $env:USERPROFILE\.hermes\sage.env
# SAGE_BASE_URL=https://your-sage-host:8743
# SAGE_API_KEY=<from _create_profile.py on server>
# SAGE_AGENT_ID=hermes-windows

# Hermes config
hermes config set memory.provider sage-postgres
hermes memory status
```

### Tests

`tests/test_hermes_client_hardening.py` — stub `agent.memory_provider` like
`test_prefetch_budget.py` does, then test banner text and permission helper.

---

## 5. Running as a direct Hermes memory plugin

After R8 train merges, **no further code is required** for automatic memory:

| Step | Command / setting |
|---|---|
| Server running | `start_server.sh` on SAGE host |
| Plugin installed | `install_memory_provider.ps1` or copy to `~/.hermes/plugins/sage-postgres/` |
| Credentials | `~/.hermes/sage.env` mode 600 |
| Hermes config | `memory.provider: sage-postgres` |
| Verify | `hermes memory status` → available |

**Lifecycle hooks implemented:**

| Hermes hook | SAGE action |
|---|---|
| `initialize(session_id)` | Load config, bind session |
| `prefetch(query)` | POST `/memory/context` + GET `/profile/doc` |
| `sync_turn(user, assistant)` | POST ensure conversation + append messages |
| `on_memory_write(...)` | POST `/memory/store` |
| `get_tool_schemas()` | Empty unless `SAGE_TOOL_TIER=full` |
| `shutdown()` | No-op (stateless HTTP) |

**Future work (not blocking plugin use):**

- Procedural skills (Phase S0–S5, `docs/skills/PRD.md`)
- API key rotation API (R8-S3 deferred)
- Shared rate limits for multi-instance (R8-S4 deferred)

---

## 6. How to debug memory issues

1. **Server health:** `curl http://127.0.0.1:8744/health`
2. **Auth:** wrong key → 401; check `SAGE_API_KEY` prefix matches profile
3. **Prefetch empty:** check logs for one WARNING per session; verify `/memory/context` manually
4. **Turns not persisting:** `sync_turn` failures are logged once; check conversation ensure endpoint
5. **Inspector:** authenticated GET `/inspect` (HTML view of profile memory)
6. **Recall telemetry:** grep server log for `recall_signal` JSON lines

---

## 7. File map (R8 touch points)

| File | R8 change |
|---|---|
| `src/sage_mcp_server.py` | S1, R1, S2 |
| `client/hermes/memory_provider/__init__.py` | H1 |
| `tests/test_production_guards.py` | S1 |
| `tests/test_store_embedding_guard.py` | S2 |
| `tests/test_hermes_client_hardening.py` | H1 |
| `scripts/verify_r3_deploy.sh` | S1 deploy check |
