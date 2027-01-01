# SAGE Linux Update Handoff — for Claude / Hermes Agent

**Mission:** Upgrade an **existing** SAGE PostgreSQL memory server on a Linux box to the latest security + CI fixes, reinstall the Hermes connector, restart services, and prove the stack is healthy.

**Target branch:** `fix/security-and-ci-test` ([PR #7](https://github.com/3s10/sage-postgres/pull/7)) — CI green as of 2026-07-09.

**Do not:** wipe the database, rotate API keys, or expose port `8744` to the LAN unless explicitly asked.

---

## Topology (unchanged)

```
Hermes agent(s)  ──HTTPS :8743──►  nginx  ──loopback :8744──►  FastAPI  ──►  PostgreSQL 16 + pgvector
```

- Agents connect on **8743** (TLS).
- FastAPI binds **127.0.0.1:8744** only.
- PostgreSQL stays **localhost:5432**.

---

## Variables — set before running commands

Adjust if this host differs:

```bash
export SAGE_REPO="${SAGE_REPO:-$HOME/sage-postgres}"
export SAGE_BRANCH="fix/security-and-ci-test"
export HERMES_DIR="${HERMES_DIR:-$HOME/.hermes}"
```

If the repo lives elsewhere, set `SAGE_REPO` first.

---

## What this update changes (brief)

| Area | Change |
|------|--------|
| **Network** | `start_server.sh` and `.env` default to `SAGE_HOST=127.0.0.1` (not `0.0.0.0`) |
| **Auth** | Per-IP failed-auth rate limit; timing-oracle mitigation on bad API keys |
| **Attachments** | Text/json/xml MIME only (no PNG/PDF until scanning exists) |
| **Schema** | Adds `schema/08_retention.sql`; profiles RLS documented (ENABLE, not FORCE) |
| **Hermes** | `sage-postgres` MemoryProvider plugin for automatic turn-by-turn memory |
| **PII** | Evasion-obfuscated emails redact correctly under `SAGE_PII_POLICY=reject` |

---

## Phase 0 — Preconditions

Run as the user that owns SAGE and Hermes (the deploy account on the host):

```bash
command -v git python3 psql nginx curl systemctl >/dev/null
test -d "$SAGE_REPO/.git" || { echo "Missing repo at $SAGE_REPO"; exit 1; }
test -f "$SAGE_REPO/.env" || { echo "Missing $SAGE_REPO/.env — create from docs/INSTALL.md §1.4"; exit 1; }
```

Confirm PostgreSQL is up:

```bash
pg_isready -h localhost -p 5432
```

---

## Phase 1 — Stop the running API

Try user systemd first, then fall back to manual process:

```bash
if systemctl --user is-active sage-mcp.service &>/dev/null; then
  systemctl --user stop sage-mcp.service
  echo "Stopped sage-mcp.service"
elif pgrep -f "uvicorn sage_mcp_server:app" >/dev/null; then
  pkill -f "uvicorn sage_mcp_server:app" || true
  sleep 2
  echo "Stopped uvicorn process"
else
  echo "No running SAGE API found (may already be stopped)"
fi
```

---

## Phase 2 — Pull the update branch

```bash
cd "$SAGE_REPO"
git fetch origin
git checkout "$SAGE_BRANCH"
git pull --ff-only origin "$SAGE_BRANCH"
git log -1 --oneline
```

Expected tip (or newer): `fix(security): consolidate CI and adversarial review remediations` or subsequent CI-fix commits.

---

## Phase 3 — Python dependencies

```bash
cd "$SAGE_REPO"
python3 -m venv .venv
.venv/bin/pip install -U pip
.venv/bin/pip install -r src/requirements-server.txt -r src/requirements-migrate.txt
.venv/bin/pip install -e '.[dev]'
# Only if you use hermes_ingest.py for bulk imports:
# .venv/bin/pip install -r src/requirements-ingest.txt
```

---

## Phase 4 — `.env` hardening (merge, do not overwrite secrets)

**Important:** Open `.env` and **add or update** these keys. Keep existing passwords and API keys.

```bash
cd "$SAGE_REPO"
grep -q '^SAGE_HOST=' .env || echo 'SAGE_HOST=127.0.0.1' >> .env
grep -q '^SAGE_AUTH_FAILURE_LIMIT=' .env || echo 'SAGE_AUTH_FAILURE_LIMIT=50' >> .env
```

Manually verify in `.env`:

```ini
SAGE_HOST=127.0.0.1
SAGE_PORT=8744
SAGE_WORKERS=1
SAGE_RATE_LIMIT_RPM=1000
SAGE_AUTH_FAILURE_LIMIT=50
SAGE_PII_POLICY=reject
SAGE_ENV=production
```

Ensure file mode:

```bash
chmod 600 .env
```

---

## Phase 5 — Schema update (idempotent)

Load credentials from `.env`, then redeploy schema. Uses `SAGE_SCHEMA_DSN` (postgres/superuser).

```bash
cd "$SAGE_REPO"
set -a
source .env
set +a

bash schema/deploy_schema.sh "$SAGE_SCHEMA_DSN"
psql "$SAGE_SCHEMA_DSN" -f schema/verify_schema.sql
```

Every `ok` column in `verify_schema.sql` must be `t`. If deploy fails, **stop** and report the error — do not restart the API.

---

## Phase 6 — Start the API (pick one method)

### Option A — systemd user service (recommended)

If `~/.config/systemd/user/sage-mcp.service` exists, ensure `ExecStart` uses loopback:

```ini
ExecStart=/home/<USER>/sage-postgres/.venv/bin/uvicorn sage_mcp_server:app --host 127.0.0.1 --port 8744 --workers 1
```

Then:

```bash
systemctl --user daemon-reload
systemctl --user enable --now sage-mcp.service
systemctl --user status sage-mcp.service --no-pager
```

### Option B — `start_server.sh` (interim / manual)

The script now respects `SAGE_HOST` from `.env` (defaults to `127.0.0.1`):

```bash
cd "$SAGE_REPO"
nohup bash start_server.sh > /tmp/sage-mcp.log 2>&1 &
sleep 2
```

### Smoke — loopback only

```bash
ss -tlnp | grep 8744
# MUST show 127.0.0.1:8744 — NOT 0.0.0.0:8744

curl -s http://127.0.0.1:8744/health
# → {"status":"healthy","version":"2.0.0"}

curl -s http://127.0.0.1:8744/ready
# → {"status":"ready"}
```

If nginx TLS front is configured:

```bash
curl --cacert "$HERMES_DIR/certs/sage-mcp.crt" "https://$(hostname -I | awk '{print $1}'):8743/health"
```

---

## Phase 7 — Validation gates (live DB)

```bash
cd "$SAGE_REPO"
set -a
source .env
set +a

# CI profile + API key must already exist from initial install.
# If gates complain about SAGE_API_KEY, re-run:
#   .venv/bin/python tests/seed_ci_profile.py
# and append printed key to .env as SAGE_API_KEY=...

.venv/bin/python tests/run_all_gates.py --require-live
```

**All gates must PASS.** If any fail, capture full output and stop.

Quick offline pytest (no DB required):

```bash
.venv/bin/python -m pytest \
  tests/test_pii_guard.py \
  tests/test_guard.py \
  tests/test_sage_auth.py \
  tests/test_module_reload.py \
  -q
```

---

## Phase 8 — Hermes connector + MemoryProvider

Reinstall connector files into `~/.hermes` (safe to re-run; does **not** overwrite existing `sage.env`):

```bash
cd "$SAGE_REPO"
bash client/hermes/install_connector.sh
```

Verify CLI:

```bash
"$HERMES_DIR/bin/sage-memory" health
"$HERMES_DIR/bin/sage-memory" store "post-upgrade smoke test $(date -Iseconds)" --type agent_memory
"$HERMES_DIR/bin/sage-memory" search "post-upgrade smoke"
```

### `sage.env` (edit if missing values)

File: `~/.hermes/sage.env` (mode `600`)

**Agent on the same host as SAGE:**

```ini
SAGE_BASE_URL=http://127.0.0.1:8744
SAGE_API_KEY=<existing shared key — do not rotate unless asked>
SAGE_AGENT_ID=hermes
```

**Remote agent via nginx TLS:**

```ini
SAGE_BASE_URL=https://<sage-host-or-lan-ip>:8743
SAGE_API_KEY=<existing shared key>
SAGE_AGENT_ID=hermes
SAGE_CA_CERT=/home/<USER>/.hermes/certs/sage-mcp.crt
```

### Enable automatic turn-by-turn memory (MemoryProvider)

In `~/.hermes/config.yaml`, set the memory provider:

```yaml
memory:
  provider: sage-postgres
```

Plugin files are installed to:

- `~/.hermes/plugins/sage-postgres/__init__.py`
- `~/.hermes/plugins/sage-postgres/plugin.yaml`

Restart or start a **new** Hermes session after changing `config.yaml`.

---

## Phase 9 — Post-update checklist

Report back with this checklist filled in:

- [ ] `git branch --show-current` → `fix/security-and-ci-test`
- [ ] `ss -tlnp | grep 8744` → `127.0.0.1:8744` only
- [ ] `curl http://127.0.0.1:8744/health` → healthy
- [ ] `run_all_gates.py --require-live` → all PASS
- [ ] `sage-memory health` → healthy
- [ ] `sage-memory store` + `search` round-trip works
- [ ] Hermes `memory.provider: sage-postgres` set (if automatic ingestion desired)
- [ ] nginx `:8743` health OK (if TLS front in use)

---

## Troubleshooting

| Symptom | Likely cause | Fix |
|---------|----------------|-----|
| `8744` on `0.0.0.0` | Old `start_server.sh` or missing `SAGE_HOST` | Set `SAGE_HOST=127.0.0.1` in `.env`, restart API |
| Gate 06 / migration `python` not found | Wrong venv path | `export SAGE_VENV_PYTHON=$SAGE_REPO/.venv/bin/python` |
| `401` from API | Wrong or missing `SAGE_API_KEY` | Check `~/.hermes/sage.env` matches server profile |
| TLS verify fail on remote agent | Self-signed cert not pinned | Set `SAGE_CA_CERT` to `~/.hermes/certs/sage-mcp.crt` |
| `422` on attachment upload | PNG/PDF no longer allowed | Use `text/plain` or `application/json` only |
| Schema verify `profiles` FORCE fails | Expected — profiles is ENABLE-only | `verify_schema.sql` on this branch checks ENABLE for profiles, FORCE for tenant tables |

---

## Rollback (if upgrade fails)

```bash
cd "$SAGE_REPO"
systemctl --user stop sage-mcp.service 2>/dev/null || pkill -f "uvicorn sage_mcp_server" || true
git checkout main   # or previous known-good tag/branch
git pull
# restart API using Phase 6
```

Schema changes are additive (`08_retention.sql`); rollback does not require DB drop.

---

## Reference docs in repo

| Doc | Purpose |
|-----|---------|
| `docs/INSTALL.md` | Full greenfield install |
| `docs/DEPLOYMENT.md` | Production hardening, firewall, backups |
| `client/hermes/README.md` | Hermes client details |
| `docs/OPERATIONS.md` | Day-2 operations |

---

## One-liner summary for the agent

> Pull `fix/security-and-ci-test` into `~/sage-postgres`, merge `.env` hardening (`SAGE_HOST=127.0.0.1`, `SAGE_AUTH_FAILURE_LIMIT=50`), run idempotent `schema/deploy_schema.sh`, restart the API on loopback `:8744`, pass `run_all_gates.py --require-live`, reinstall Hermes connector, verify `sage-memory health`, optionally set `memory.provider: sage-postgres` in `~/.hermes/config.yaml`.
