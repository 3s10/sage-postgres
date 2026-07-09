# SAGE v2.0 — Full Install Runbook (Server + Hermes Clients)

The complete, **verified** procedure for standing up a SAGE server from scratch
and connecting Hermes agents. This is the practical path executed and gate-tested
on 2026-07-08; `docs/DEPLOYMENT.md` adds production hardening detail
(resources, backups, cron), `docs/OPERATIONS.md` covers day-2.

Topology:

```
Hermes agents (Linux/Windows/VMs)
        │  HTTPS :8743 (nginx, TLS 1.3)
        ▼
sage host:  nginx → FastAPI (:8744, loopback only) → PostgreSQL 16 + pgvector
```

---

## Part 1 — Server

### 1.1 Packages

Ubuntu 22.04+ / Debian 12+ (add the PGDG apt repo first if the distro lacks
PostgreSQL 16 packages — see `docs/DEPLOYMENT.md` §3):

```bash
sudo apt install -y postgresql-16 postgresql-16-pgvector postgresql-16-pgaudit \
  postgresql-client-16 python3-venv python3-pip nginx
```

Enable pgAudit preload (requires restart):

```bash
sudo sed -i "s/#shared_preload_libraries = ''/shared_preload_libraries = 'pgaudit'/" \
  /etc/postgresql/16/main/postgresql.conf
sudo systemctl restart postgresql
```

Keep PostgreSQL listening on localhost only (the default). Agents never talk to
5432 directly.

### 1.2 Repo, venv, dependencies

```bash
git clone https://github.com/3s10/sage-postgres.git
cd sage-postgres
python3 -m venv .venv
.venv/bin/pip install -r src/requirements-server.txt -r src/requirements-migrate.txt
.venv/bin/pip install -e '.[dev]'          # test/gate deps (incl. psycopg2-binary, argon2-cffi)
.venv/bin/pip install -r src/requirements-ingest.txt   # only if using hermes_ingest.py
```

### 1.3 Database, schema, role passwords

```bash
sudo -u postgres psql -c "CREATE DATABASE sage;"
sudo -u postgres psql -c "ALTER ROLE postgres WITH PASSWORD 'CHANGE_ME_super';"

# Deploy schema — idempotent, safe to re-run after any partial failure
bash schema/deploy_schema.sh "postgresql://postgres:CHANGE_ME_super@localhost:5432/sage"

# Roles are created NOLOGIN by the schema; enable logins AFTER the deploy
sudo -u postgres psql -d sage <<'EOF'
ALTER ROLE sage_app       WITH LOGIN PASSWORD 'CHANGE_ME_app';
ALTER ROLE sage_migrator  WITH LOGIN PASSWORD 'CHANGE_ME_migrator';
EOF

# pgAudit objects (needs the preload from 1.1)
sudo -u postgres psql -d sage -f schema/02_pgaudit.sql

# Verify — every check must return t
sudo -u postgres psql -d sage -f schema/verify_schema.sql
```

> **Pitfall (learned the hard way):** avoid driving deploys through
> `sudo -u postgres psql -f <file>` from a home directory — if `$HOME` is mode
> 750 the postgres OS user cannot read the files, and non-interactive sessions
> hang on the sudo password prompt. Use TCP password DSNs, as above.

### 1.4 `.env`

Create `<repo>/.env` (mode 600):

```bash
SAGE_DSN=postgresql://sage_app:CHANGE_ME_app@localhost:5432/sage
SAGE_MIGRATE_DSN=postgresql://sage_migrator:CHANGE_ME_migrator@localhost:5432/sage
SAGE_SCHEMA_DSN=postgresql://postgres:CHANGE_ME_super@localhost:5432/sage

SAGE_HOST=127.0.0.1
SAGE_PORT=8744
SAGE_WORKERS=1
SAGE_RATE_LIMIT_RPM=1000
SAGE_AUTH_FAILURE_LIMIT=50
SAGE_LOG_LEVEL=INFO
SAGE_ENV=production
SAGE_PII_POLICY=reject
```

### 1.5 Profiles and API keys

```bash
# Shared multi-agent profile — prints PROFILE_ID and API_KEY once; save them
.venv/bin/python _create_profile.py shared-agents

# CI/test profile for the validation gates; prints its API key
.venv/bin/python tests/seed_ci_profile.py
```

Append to `.env` (the gates read these):

```bash
SAGE_TEST_PROFILE=00000000-0000-4000-8000-c10000000001
SAGE_API_KEY=<key printed by seed_ci_profile.py>
```

`_clean_slate.py` drops and recreates the `sage` DB + roles if you ever need a
true restart (uses `SAGE_SCHEMA_DSN`; destructive).

### 1.6 Run the API as a service

**Dedicated server** (root, `/opt/sage-mcp` layout): use
`config/sage-mcp.service` → `/etc/systemd/system/` (see `deploy/README.md`).

**Interim / user-owned host** (no sudo needed) — `~/.config/systemd/user/sage-mcp.service`:

```ini
[Unit]
Description=SAGE MCP HTTP Server
After=network.target

[Service]
WorkingDirectory=/path/to/sage-postgres
Environment=PYTHONPATH=/path/to/sage-postgres/src
EnvironmentFile=/path/to/sage-postgres/.env
ExecStart=/path/to/sage-postgres/.venv/bin/uvicorn sage_mcp_server:app --host 127.0.0.1 --port 8744 --workers 1
Restart=always
RestartSec=5s

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now sage-mcp.service
loginctl enable-linger $USER        # keep it running without a login session
curl -s http://127.0.0.1:8744/health   # → {"status":"healthy",...}
```

### 1.7 TLS front (nginx :8743)

One-shot for a single-host install — generates a self-signed cert with the
host's LAN-IP **and** hostname SANs, installs `config/sage_nginx.conf` into the
systemd-managed nginx, pins a client-readable cert copy at
`~/.hermes/certs/sage-mcp.crt`, and opens 8743 from the LAN subnet in ufw:

```bash
sudo bash deploy/setup_nginx_local.sh
curl --cacert ~/.hermes/certs/sage-mcp.crt https://<lan-ip>:8743/health
```

For a hardened dedicated server, follow `docs/DEPLOYMENT.md` §2 and §7 instead
(CA-signed or internally-trusted certs, ufw scoped to the agent subnet).
Never expose 8744 or 5432 beyond loopback.

### 1.8 Validation gates

```bash
set -a; source .env; set +a
.venv/bin/python tests/run_all_gates.py
```

All gates must PASS. Gate 09 skips unless TLS is up; use `--require-live` for
production cutover. Notes:

- Gate 00 deploys to the DB in `SAGE_SCHEMA_DSN`. Point it at a scratch DB
  (`.../sage_test`) to keep gate runs off the live schema.
- Gate 06 runs the migrator with the repo venv by default; override with
  `SAGE_VENV_PYTHON=/path/to/python` if your venv lives elsewhere.
- The suite is re-runnable; test fixtures clean up after themselves.

---

## Part 2 — Hermes clients

Full client guide (Linux, macOS, Windows): **`client/hermes/README.md`**.
Short version:

```bash
# On each Linux agent machine
bash client/hermes/install_connector.sh
vi ~/.hermes/sage.env        # SAGE_BASE_URL, SAGE_API_KEY, SAGE_AGENT_ID
~/.hermes/bin/sage-memory health
~/.hermes/bin/sage-memory store "hello from $(hostname)" && \
~/.hermes/bin/sage-memory search "hello"
```

- Agents that should **share** memory use the **same** API key.
- Agent on the SAGE host: `SAGE_BASE_URL=http://127.0.0.1:8744`.
- Remote agents: `SAGE_BASE_URL=https://<sage-hostname>:8743` with
  `SAGE_CA_CERT` pointing at the pinned cert. With a self-signed cert, connect
  by a hostname listed in the cert SAN (add a hosts entry if not in DNS).
- Windows: step-by-step in `client/hermes/README.md`.

---

## Part 3 — Moving the server later

1. New server: Part 1 above (schema deploy is idempotent).
2. Data: `pg_dump sage` on the old host → `pg_restore`/`psql` on the new one.
   Profiles and API-key hashes live in the DB, so existing agent keys keep
   working.
3. Clients: update `SAGE_BASE_URL` (and the pinned cert) in each agent's
   `~/.hermes/sage.env`. Nothing else changes.
4. Re-run `tests/run_all_gates.py` on the new host before cutover.

## Troubleshooting quick hits

| Symptom | Cause / fix |
|:---|:---|
| `role "sage_app" already exists` on deploy | Fixed — deploy is idempotent; `git pull` if you see this |
| `psql: Permission denied` reading schema files as postgres | Home dir not traversable by postgres OS user — use TCP DSNs, not `sudo -u postgres` |
| Gates fail with `ModuleNotFoundError` | Shell gates found system python — run via `run_all_gates.py` (fixes PATH) or set `SAGE_VENV_PYTHON` |
| 422 on store/feedback | PII policy rejection (by design) or size/content-type mismatch |
| 401 with a fresh key | Key not rotated where you think — prefix in DB (`profiles.api_key_prefix`) must match first 16 chars |
| TLS verify fails from Windows | Connecting by IP but cert has hostname-only SAN — connect by hostname or regenerate cert with IP SAN (`deploy/setup_nginx_local.sh` does both SANs) |
