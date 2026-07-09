# Merge Note — PR #7: Security Hardening & CI Consolidation

**Merged:** 2026-07-09  
**Merge commit:** `2cc89b8933b778e3157389efdb24f586c97df0f9`  
**PR:** https://github.com/3s10/sage-postgres/pull/7  
**Branch merged:** `fix/security-and-ci-test` → `main`  
**Production validation:** Linux host `tristen` — all 12 gates PASS (2026-07-09)

---

## Summary

This merge brings together months of schema-deploy fixes, Fable adversarial-review remediation, Hermes client packaging, and a focused security hardening pass. It is the **recommended production baseline** for SAGE v2.0 as of July 2026.

---

## What landed

### Security

| Change | Detail |
|--------|--------|
| Loopback bind | `SAGE_HOST=127.0.0.1` default; `start_server.sh` no longer binds `0.0.0.0:8744` |
| Auth flood limit | `SAGE_AUTH_FAILURE_LIMIT=50` — per-IP failed-auth rate limit before Argon2 |
| Timing oracle | Decoy Argon2 verify on API-key prefix miss |
| Attachments | Text/json/xml MIME only (PNG/PDF removed until malware scanning) |
| PII evasion | Redact path aligns spans with normalized text |
| Multi-worker | `SAGE_WORKERS > 1` blocked until shared rate-limit backend exists |
| Tool calls | Structured `ToolCall` Pydantic models on message append |

### Schema & CI

- Idempotent schema deploy fixes (`pgvector` extension name, role creation, privilege-safe gate 01)
- `schema/08_retention.sql` added to deploy pipeline
- `profiles` table: RLS **ENABLE** only (not FORCE) — provisioning via `create_sage_profile()` SECURITY DEFINER
- Tenant tables: RLS **FORCE** unchanged
- `verify_schema.sql` and gate 01 aligned on the above distinction
- Gate 06 defaults to `python3` (no hardcoded home-directory venv path)
- Tenant-boundary lint whitelists `_tune_hnsw_ef_search` (transaction-local GUC only)

### Hermes integration

- `client/hermes/` — CLI (`sage-memory`), install script, skill, plugin manifests
- `memory_provider/sage-postgres` — automatic turn-by-turn memory via `memory.provider: sage-postgres`
- `docs/INSTALL.md` — full server + client runbook
- `docs/HERMES_LINUX_UPDATE_HANDOFF.md` — agent-executable upgrade guide

### Documentation

- `docs/INSTALL.md`, `deploy/setup_nginx_local.sh`
- Fable remediation notes in `reviews/remediation_verification_2026-07-04.md`

---

## Production verification (2026-07-09)

Executed on Linux per `docs/HERMES_LINUX_UPDATE_HANDOFF.md`:

| Check | Result |
|-------|--------|
| API bind | `127.0.0.1:8744` only (not `0.0.0.0`) |
| Health | `{"status":"healthy","version":"2.0.0"}` |
| Gates 00–12 | All PASS |
| HNSW p95 | 1.2 ms |
| Hermes MemoryProvider | `sage-postgres` configured |
| `sage-memory` CLI | Store + search round-trip OK |

---

## Upgrade path (existing installs)

```bash
cd ~/sage-postgres
git checkout main
git pull
# Follow docs/HERMES_LINUX_UPDATE_HANDOFF.md for full steps
```

Key `.env` additions:

```ini
SAGE_HOST=127.0.0.1
SAGE_AUTH_FAILURE_LIMIT=50
```

Schema (idempotent):

```bash
set -a; source .env; set +a
bash schema/deploy_schema.sh "$SAGE_SCHEMA_DSN"
```

---

## Known deferred items (not in this merge)

- Argon2 verify fully inside PostgreSQL (`pg_argon2` / auth sidecar) — hash still crosses app boundary briefly
- Shared rate-limit backend for multi-worker / multi-replica deployments
- Presidio or stronger PII for regulated workloads
- Binary attachment scanning (ClamAV or magic-byte pipeline)

---

## Branches superseded

After this merge, treat **`main`** as canonical. These branches were integrated or obsoleted:

- `fix/ci-schema-deploy`
- `fix/fable-review-remediation` (partial — AutoMem harness doc only on that branch tip)
- `fix/security-and-ci-test`

Safe to delete remote feature branches after confirming `main` matches production (`2cc89b8` or later).

---

## Rollback

```bash
git checkout 134c811   # pre-PR#7 main tip
# restart API; schema changes are additive — no DB drop required
```

For operational rollback on a live host, prefer re-deploying the prior git tag and restarting the API rather than reverting schema objects individually.

---

*Recorded by merge operator after PR #7 merge and live-host gate validation.*
