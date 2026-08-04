# Host Verification & Extended Testing

How to confirm your Linux SAGE host matches `main` after PR #7, and how to test beyond the basic 12 gates.

---

## Quick: am I on the right version?

On the SAGE host:

```bash
cd ~/sage-postgres
git checkout main
git pull origin main

bash scripts/verify_host.sh
```

**Expected:**

- Branch `main`, commit at or after `414cce8` (includes `docs/MERGE_NOTE_PR7.md`)
- `.env`: `SAGE_HOST=127.0.0.1`, `SAGE_WORKERS=1`, `SAGE_PII_POLICY=reject`
- `8744` bound to `127.0.0.1` only
- Health + ready probes OK
- `sage-memory health` OK

**Full validation** (gates + live pytest — ~2–3 min):

```bash
bash scripts/verify_host.sh --full
```

---

## Testing tiers

Think of testing in layers. You already passed **Tier 2** during the upgrade. Use the higher tiers after config changes or before trusting new agents.

### Tier 1 — Smoke (daily, automated)

| Check | Command |
|-------|---------|
| Health | `curl -sf http://127.0.0.1:8744/health` |
| Ready | `curl -sf http://127.0.0.1:8744/ready` |
| TLS (if nginx) | `curl --cacert ~/.hermes/certs/sage-mcp.crt https://<host>:8743/health` |
| Disk | `df -h /var/lib/postgresql` |
| Cron | See `docs/OPERATIONS.md` § Daily checks |

Schedule via cron or systemd timer. Alert on any failure.

### Tier 2 — Validation gates (weekly / after any deploy)

**Restart first.** Gates hit live HTTP; uvicorn keeps old code until restarted.

```bash
cd ~/sage-postgres
git pull origin main
systemctl --user restart sage-mcp.service
sleep 2

set -a; source .env; set +a
export SAGE_TEST_DSN="${SAGE_TEST_DSN:-$SAGE_DSN}"
.venv/bin/python tests/run_all_gates.py --require-live
```

Or use `bash scripts/verify_host.sh --full` (includes start-time vs `src/` commit check in section 3).

All 12 gates must **PASS** (not SKIP). This is what CI and your upgrade run used.

| Gate | What it proves |
|------|----------------|
| 00 | Schema deploy + verify |
| 01 | Tables, indexes, RLS flags |
| 02 | Tenant A cannot read tenant B (DB layer) |
| 03 | API key auth (401/200) |
| 04 | 20 concurrent connections |
| 05 | pgAudit logging |
| 06 | Migration dry-run |
| 07 | HNSW search latency |
| 08 | Health/readiness HTTP |
| 09 | TLS cert validity |
| 10 | PII reject on store |
| 11 | Attachment route security |
| 12 | Hermes ingest imports |

### Tier 3 — CI pytest suite (weekly / before merge to production)

Matches GitHub Actions `schema-and-gates` job:

```bash
cd ~/sage-postgres
set -a; source .env; set +a
export SAGE_TEST_DSN="$SAGE_DSN"
export SAGE_SCHEMA_DSN="$SAGE_SCHEMA_DSN"

# CI never sets SAGE_ENV=production — TestClient imports sage_mcp_server at import
# time; production guards (store embedding verify, budget_chars=0) reject fixtures.
unset SAGE_ENV

PYTHONPATH=src .venv/bin/python -m pytest \
  tests/test_guard.py \
  tests/test_pii_guard.py \
  tests/test_migrate_hotfix.py \
  tests/test_server_security.py \
  tests/test_tenant_http_isolation.py \
  tests/test_message_sequence.py \
  -v --tb=short

.venv/bin/python scripts/lint_tenant_boundary.py
```

**What this adds beyond gates:**

- HTTP-layer cross-tenant IDOR tests (`test_tenant_http_isolation.py`)
- Concurrent message sequence uniqueness (`test_message_sequence.py`)
- PII in metadata rejection
- SQL error leakage checks
- Hermes reingest idempotency (`test_migrate_hotfix.py`)

Or run everything via:

```bash
bash scripts/verify_host.sh --full
```

> **SAGE_ENV:** `verify_host.sh --full` unsets `SAGE_ENV` before pytest (matches CI). Gates use your `.env` and hit the live systemd service. Do not `source .env` and run `pytest` without `unset SAGE_ENV` on production hosts — import-time guards reject synthetic fixture embeddings.

### Tier 4 — Hermes end-to-end (after agent config changes)

See **`client/hermes/INSTALL.md`** for install/update. Quick recall test:

```bash
MARKER="e2e-$(date +%s)"
~/.hermes/bin/sage-memory store "$MARKER — user prefers vim" --type user_profile
~/.hermes/bin/sage-memory search "vim preferences"
# Expect the stored text in results JSON
```

**MemoryProvider path** (automatic turn-by-turn):

1. Confirm `~/.hermes/config.yaml`:

   ```yaml
   memory:
     provider: sage-postgres
   ```

2. Start a **new** Hermes session.

3. Tell the agent something unique: *"Remember that my project codename is NEBULA-7."*

4. Start a **second** session (or `/clear`) and ask: *"What is my project codename?"*

5. Pass = agent retrieves NEBULA-7 from SAGE memory.

**TLS remote agent** (if not on SAGE host):

```bash
# From agent machine
export SAGE_CA_CERT=~/.hermes/certs/sage-mcp.crt
~/.hermes/bin/sage-memory health
```

### Tier 5 — Load & adversarial (monthly / before scaling)

| Test | Command | Pass criteria |
|------|---------|---------------|
| Auth bench | `PYTHONPATH=src .venv/bin/python scripts/bench_auth.py` | No errors; note req/s |
| Memory bench | `PYTHONPATH=src .venv/bin/python scripts/bench_memory.py` | 100 searches complete |
| Ingest bench | `PYTHONPATH=src .venv/bin/python scripts/bench_ingest.py` | Completes without error |
| Wrong API key | `curl -s -o /dev/null -w '%{http_code}' -H 'Authorization: Bearer bad' -X POST http://127.0.0.1:8744/api/v1/memory/search -d '{"embedding":[0.1]+[0]*383,"top_k":1}'` | `401` |
| PII inject | Store text with `123-45-6789` via API | `422` |
| LAN exposure | From another machine: `curl --connect-timeout 2 http://<sage-ip>:8744/health` | **Connection refused** |
| Binary attachment | Upload `image/png` via API | `422` |

### Tier 6 — Backup & restore drill (quarterly)

See `docs/OPERATIONS.md` and `docs/DEPLOYMENT.md`:

1. `pg_dump` the `sage` database
2. Restore to a scratch DB (`sage_test`)
3. Point `SAGE_SCHEMA_DSN` at scratch DB
4. Run Gate 01 only against scratch

---

## Configuration checklist

| Setting | Required value | Where |
|---------|----------------|-------|
| `SAGE_HOST` | `127.0.0.1` | `~/sage-postgres/.env` |
| `SAGE_WORKERS` | `1` | `.env` |
| `SAGE_PII_POLICY` | `reject` | `.env` |
| `SAGE_AUTH_FAILURE_LIMIT` | `50` (recommended) | `.env` |
| `SAGE_BASE_URL` | `http://127.0.0.1:8744` (same host) or `https://<host>:8743` (remote) | `~/.hermes/sage.env` |
| `memory.provider` | `sage-postgres` (if auto memory) | `~/.hermes/config.yaml` |
| nginx | Proxies `:8743` → `127.0.0.1:8744` | `/etc/nginx/conf.d/sage-mcp.conf` |
| ufw | Allow `8743` from agent subnet only; **not** `8744` | `sudo ufw status` |

---

## Sync after this doc

```bash
cd ~/sage-postgres
git pull origin main
bash scripts/verify_host.sh --full
```

---

## When something fails

| Failure | First action |
|---------|--------------|
| Wrong git commit | `git checkout main && git pull` |
| `0.0.0.0:8744` | Fix `SAGE_HOST` in `.env`, restart API |
| Gate 03 / 401 | Check `SAGE_API_KEY` in `.env` and `~/.hermes/sage.env` match |
| Gate 09 TLS | Re-run `sudo bash deploy/setup_nginx_local.sh` or renew cert |
| Hermes memory empty | Confirm `memory.provider: sage-postgres` + new session |
| pytest event-loop errors | Ensure `.venv` matches repo: `pip install -e '.[dev]'` |

See also: `docs/MERGE_NOTE_PR7.md`, `docs/HERMES_LINUX_UPDATE_HANDOFF.md`, `docs/OPERATIONS.md`.
