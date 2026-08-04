# SAGE v2.0 — Server Deployment Guide

Install SAGE on a **dedicated Linux server VM**, not a developer laptop. This guide assumes Ubuntu 24.04 LTS on a `sage-server` VM with agents (Hermes and others) connecting over a private 10GbE network.

---

## 1. VM Requirements

| Resource | Minimum | Recommended (dual Xeon 6500 host) |
|:---|:---|:---|
| OS | Ubuntu 22.04+ / Debian 12+ | Ubuntu 24.04 LTS |
| RAM | 16 GB | 32–64 GB |
| CPU | 4 vCPU | 8–16 vCPU (dedicated) |
| Disk | 50 GB SSD | 200 GB NVMe + backup volume |
| Network | 1 GbE | 10 GbE on private VLAN |

**Sibling VM:** Run Hermes on a separate VM (`hermes-main`) on the same physical host. Do not co-locate heavy LLM inference with PostgreSQL on the same VM unless resources are tightly pinned.

---

## 2. Network and Firewall

```bash
# Example: sage-server private IP
SAGE_IP=<SAGE-NET-IP>
AGENT_SUBNET=<SAGE-NET>/24

sudo ufw default deny incoming
sudo ufw allow from $AGENT_SUBNET to any port 8743 proto tcp comment 'SAGE HTTPS'
sudo ufw allow OpenSSH
sudo ufw enable
```

- **8743** — nginx TLS (agents connect here)
- **5432** — PostgreSQL **localhost only** (default after install)
- Do **not** open 8744 (FastAPI) or 5432 to the LAN

Agents use:

```
SAGE_BASE_URL=https://<SAGE-NET-IP>:8743
```

Use internal DNS (e.g. `sage.internal`) if you prefer hostnames over IPs.

---

## 3. PostgreSQL 16 + Extensions

```bash
sudo apt update
sudo apt install -y postgresql-16 postgresql-16-pgvector postgresql-16-pgaudit \
  postgresql-client-16 python3-venv python3-pip nginx

# pgAudit requires restart
sudo sed -i "s/#shared_preload_libraries = ''/shared_preload_libraries = 'pgaudit'/" \
  /etc/postgresql/16/main/postgresql.conf

# Append audit settings
sudo tee -a /etc/postgresql/16/main/postgresql.conf <<'EOF'
pgaudit.log = 'write, ddl'
log_destination = 'syslog'
EOF

sudo systemctl restart postgresql
```

### Memory tuning (example for 32 GB RAM VM)

Edit `/etc/postgresql/16/main/postgresql.conf`:

```ini
shared_buffers = 8GB
effective_cache_size = 24GB
maintenance_work_mem = 2GB
work_mem = 64MB
max_connections = 100
random_page_cost = 1.1   # SSD/NVMe
```

Restart PostgreSQL after changes.

---

## 4. Database and Schema

```bash
sudo -u postgres psql -c "CREATE DATABASE sage;"

# Clone repo or copy deployment bundle to server
cd /opt
sudo git clone https://github.com/3s10/sage-postgres.git sage-mcp
# Or: rsync from build machine

cd /opt/sage-mcp
sudo bash schema/deploy_schema.sh "postgresql://postgres@localhost/sage"

# Roles are created NOLOGIN by 00_extensions.sql — enable logins AFTER deploy
# (use strong secrets in production)
sudo -u postgres psql -d sage <<'EOF'
ALTER ROLE sage_app WITH LOGIN PASSWORD 'CHANGE_ME_app';
ALTER ROLE sage_migrator WITH LOGIN PASSWORD 'CHANGE_ME_migrator';
ALTER ROLE sage_schema_owner WITH LOGIN PASSWORD 'CHANGE_ME_owner';
EOF

# pgAudit objects (after shared_preload_libraries restart)
sudo -u postgres psql -d sage -f schema/02_pgaudit.sql
```

`deploy_schema.sh` is idempotent — safe to re-run after a partial failure.

Verify:

```bash
sudo -u postgres psql -d sage -f schema/verify_schema.sql
```

---

## 5. Create Shared Memory Profile

All agents that should share memory use **one profile**. With `SAGE_SCHEMA_DSN`
set (or present in `.env`):

```bash
cd /opt/sage-mcp
.venv/bin/python _create_profile.py shared-agents
# → prints PROFILE_ID and API_KEY once — save both
```

Store `API_KEY` in each agent VM's secrets (not in git). Record `PROFILE_ID` for migration/ingest.

---

## 6. SAGE API Service

```bash
sudo useradd -r -s /bin/false sage || true
sudo chown -R sage:sage /opt/sage-mcp

cd /opt/sage-mcp
sudo -u sage python3 -m venv .venv
sudo -u sage .venv/bin/pip install -r src/requirements-server.txt

sudo cp .env.example /opt/sage-mcp/.env
sudo chown sage:sage /opt/sage-mcp/.env
sudo chmod 600 /opt/sage-mcp/.env
```

Edit `/opt/sage-mcp/.env`:

```ini
SAGE_DSN=postgresql://sage_app:CHANGE_ME_app@localhost:5432/sage
SAGE_HOST=127.0.0.1
SAGE_PORT=8744
SAGE_WORKERS=1
SAGE_RATE_LIMIT_RPM=2000
SAGE_LOG_LEVEL=INFO
SAGE_ENV=production
SAGE_PII_POLICY=reject
```

> **`SAGE_WORKERS` must be `1`.** The server raises `SystemExit` at import for any
> higher value (`src/sage_mcp_server.py`), because rate limiting is per-process
> in-memory and N workers would give each profile N× its configured limit. See
> R3-P3 in `docs/napmem/SECURITY_REVIEW.md` for the ceiling and the upgrade path.

Create two profiles — see **`docs/DATA_GOVERNANCE.md`**:

- **general-shared** — remote Ollama + cloud Hermes (no customer PII)
- **local-restricted** (optional) — local inference VM only, firewall-restricted

Install systemd unit (uses `.venv` and `PYTHONPATH=/opt/sage-mcp/src`):

```bash
sudo cp config/sage-mcp.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now sage-mcp
sudo systemctl status sage-mcp
```

Local check:

```bash
curl -s http://127.0.0.1:8744/health
```

---

## 7. TLS (nginx)

Generate or install certificates. Example with self-signed (lab only):

```bash
sudo openssl req -x509 -nodes -days 365 -newkey rsa:4096 \
  -keyout /etc/ssl/private/sage-mcp.key \
  -out /etc/ssl/certs/sage-mcp.crt \
  -subj "/CN=sage.internal"
sudo chmod 600 /etc/ssl/private/sage-mcp.key
```

Edit `config/sage_nginx.conf` — set `server_name` to your FQDN or IP, then:

```bash
sudo cp config/sage_nginx.conf /etc/nginx/conf.d/sage-mcp.conf
sudo nginx -t && sudo systemctl reload nginx
```

From an **agent VM**:

```bash
curl -k https://<SAGE-NET-IP>:8743/health
```

For production, use an internal CA (step-ca, cfssl) and distribute trust to agent VMs.

---

## 8. Hermes Agent Configuration

A ready-made connector (CLI + Hermes plugin + skill + installer) ships in
**`client/hermes/`** — see **`client/hermes/INSTALL.md`** for install/update steps and
`client/hermes/README.md` for usage. On each agent VM:

```bash
bash client/hermes/install_connector.sh
# then edit ~/.hermes/sage.env:
#   SAGE_BASE_URL=https://<SAGE-NET-IP>:8743
#   SAGE_API_KEY=<shared-api-key-from-step-5>
#   SAGE_AGENT_ID=<this agent's name>
~/.hermes/bin/sage-memory health
```

Embeddings are computed client-side (all-MiniLM-L6-v2, 384-dim) before
search/store calls.

**Convention:** pass agent identity in memory writes via Hermes hooks or custom middleware:

```json
{
  "text": "...",
  "fact_type": "agent_memory",
  "source": "hermes-main",
  "metadata": {"agent_id": "hermes-main", "vm": "hermes-main"}
}
```

---

## 9. Validation Gates (on server)

```bash
cd /opt/sage-mcp
.venv/bin/pip install -r src/requirements-migrate.txt requests

set -a && source .env && set +a
export SAGE_DSN SAGE_SCHEMA_DSN SAGE_BASE_URL SAGE_API_KEY

.venv/bin/python tests/run_all_gates.py --require-live
```

All gates must **PASS** (not SKIP) before production cutover.

**Pytest on the host** (full suite — separate from gates):

```bash
set -a && source .env && set +a
export PYTHONPATH=src
export SAGE_TEST_DSN="${SAGE_TEST_DSN:-$SAGE_DSN}"
unset SAGE_ENV   # required: CI never sets this; production import guards break fixtures
.venv/bin/python -m pytest -q
```

Expect ~300 passed, ~36 skipped. Production-only behavior is covered by `tests/test_production_guards.py` (explicit monkeypatch).

---

## 9b. Code updates (git pull without full redeploy)

Uvicorn does **not** auto-reload. After any pull that touches `src/` (or dependencies), restart the service **before** running gates or trusting HTTP behavior:

```bash
cd ~/sage-postgres   # or /opt/sage-mcp
git pull origin main

# Schema first if migrations changed, then restart (see scripts/deploy_sage_host.sh)
systemctl --user restart sage-mcp.service
sleep 2
curl -sf http://127.0.0.1:8744/health

bash scripts/verify_host.sh --full
```

`verify_host.sh` section 3 compares `sage-mcp` start time to the latest commit touching `src/` and **fails** if the process is older (stale in-memory code).

Prefer `bash scripts/deploy_sage_host.sh` when NapMem migrations may have changed — it applies schema then restarts in the correct order.

---

## 10. Optional: Migration from v1

Copy v1 data to server, then:

```bash
export SAGE_MIGRATE_DSN="postgresql://sage_migrator:CHANGE_ME_migrator@localhost/sage"
export SAGE_DIR=/var/lib/sage/v1-export

python3 src/sage_migrate.py --dry-run --sage-dir "$SAGE_DIR" --profile "<profile-uuid>"
python3 src/sage_migrate.py --sage-dir "$SAGE_DIR" --profile "<profile-uuid>"
```

See **`MIGRATION.md`**.

---

## 11. Directory Layout on Server

```
/opt/sage-mcp/          # Application root (git checkout)
/opt/sage-mcp/.env        # Secrets (600, owner sage)
/opt/sage-mcp/.venv/      # Python venv
/var/backups/sage/        # pg_dump output
/var/log/sage/            # Optional app logs (if not using journald only)
```

---

## Troubleshooting

| Symptom | Check |
|:---|:---|
| Agent connection refused | Firewall 8743, nginx running, correct IP |
| 401 Unauthorized | API key matches profile; prefix is first 16 chars of key |
| Slow search | `VACUUM ANALYZE`; HNSW index present; RAM tuning |
| RLS errors on migrate | Use `SAGE_MIGRATE_DSN` with `sage_migrator`, not `sage_app` |

See **`TECHNICAL_SPECIFICATION.md`** for API and schema details.
