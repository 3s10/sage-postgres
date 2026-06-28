# SAGE v2.0 — Handoff Roadmap
**Date:** 2026-06-27
**Status:** Council-Approved (PRD v2.7, 15 rounds)
**Repo:** github.com/3s10/sage-postgres

---

## Executive Summary

SAGE v2.0 is a PostgreSQL-backed memory system for AI agents. It replaces v1.0's SQLite + NumPy brute-force vector search with PostgreSQL 16 + pgvector HNSW indexes + Row-Level Security (RLS). This document contains everything needed to finish, deploy, and operate the system without asking questions.

**What works now:** Schema DDL, FastAPI server, migration/ingest scripts (Phase 0–5 fixes applied), validation gate suite.
**What still requires your environment:** Live PostgreSQL 16 + pgvector, login roles mapped to `sage_app` / `sage_migrator`, TLS certs, pgAudit cluster config.
**Status:** NOT PRODUCTION READY until gates pass against your deployment target.

---

## Architecture

```
┌─────────────────────────────────────────────────────────┐
│  Hermes Agent (2 instances)                             │
│  ┌──────────────┐    ┌──────────────┐                  │
│  │ Dell R740    │    │ Ryzen 9 AI   │                  │
│  │ (Cloud LLMs) │    │ (Local LLMs) │                  │
│  └──────┬───────┘    └──────┬───────┘                  │
│         │                   │                          │
│         └─────────┬─────────┘                          │
│                   │                                    │
│              ┌────▼────┐                               │
│              │ nginx   │  TLS 1.3, port 8743           │
│              │ (proxy)│                                │
│              └────┬────┘                               │
│                   │                                    │
│              ┌────▼────┐                               │
│              │ FastAPI │  Uvicorn, port 8744            │
│              │ MCP Svr │                                │
│              └────┬────┘                               │
│                   │                                    │
│              ┌────▼──────────────┐                    │
│              │ PostgreSQL 16     │                    │
│              │ + pgvector        │                    │
│              │ + pgAudit         │                    │
│              └───────────────────┘                    │
└─────────────────────────────────────────────────────────┘
```

### Design Principles

1. **Security by default:** RLS enforced on every table. No tenant can read another's data.
2. **Minimal dependencies:** Only 7 server dependencies. No Alembic, no slowapi, no pgvector-python.
3. **Offline embeddings:** Sentence-transformers runs in the ingest worker, not the server.
4. **Resumable migration:** Batched checkpointing with advisory locks.
5. **Immutable audit:** pgAudit → rsyslog → SIEM. No in-DB audit log.

---

## File Structure

```
sage-postgres/
├── README.md                    # Project overview (keep current)
├── LICENSE                      # MIT
├── .env.example                 # Environment variable template
│
├── schema/                      # PostgreSQL DDL (buildable in order)
│   ├── 00_extensions.sql        # ROLES FIRST + pgvector, uuid-ossp
│   ├── 01_profiles.sql            # Tenant profiles + API keys
│   ├── 02_graph.sql             # Nodes, edges, composite FKs
│   ├── 02_pgaudit.sql           # Post-restart pgAudit setup
│   ├── 03_semantic.sql          # Facts, embeddings, HNSW index
│   ├── 04_episodic.sql          # Conversations, messages, attachments
│   ├── 05_feedback.sql          # Feedback with partial indexes
│   ├── 06_migration_state.sql   # Checkpoint tracking
│   ├── 07_roles.sql             # Grants + verify_api_key function
│   └── deploy_schema.sh         # Ordered deployment script
│
├── src/                         # Python source code
│   ├── sage_mcp_server.py       # FastAPI MCP server (13 endpoints)
│   ├── sage_migrate.py         # SQLite → PostgreSQL migration
│   ├── hermes_ingest.py        # Hermes memory ingestion
│   ├── requirements-server.txt  # Server dependencies (7 packages)
│   └── requirements-ingest.txt  # Ingest dependencies (5 packages)
│
├── config/                      # Infrastructure config
│   ├── sage_nginx.conf         # TLS reverse proxy
│   └── sage-mcp.service        # systemd unit
│
├── tests/                       # Validation gate scripts
│   ├── gate_01_schema_verify.py
│   ├── gate_01_rls_isolation.py
│   ├── gate_02_api_key.py
│   ├── gate_03_pitr_restore.sh
│   ├── gate_04_connection_stress.py
│   ├── gate_05_pgaudit_e2e.sh
│   ├── gate_06_migration_dryrun.sh
│   ├── gate_07_hnsw_perf.py
│   ├── gate_08_health_probe.py
│   └── gate_09_tls_validate.sh
│
├── docs/
│   ├── TECHNICAL_SPECIFICATION.md  # Zero-assumption docs
│   └── MIGRATION.md              # v1.0 → v2.0 migration guide
│
└── reviews/                     # Council + adversarial review history
    ├── adversarial_review_v2.7.md
    ├── ponytail_adversarial_review.md
    └── ...
```

---

## Phase 1: PostgreSQL Setup (Required First)

### 1.1 Install PostgreSQL 16 + Extensions

```bash
# Ubuntu/Debian
sudo apt update
sudo apt install postgresql-16 postgresql-16-pgaudit postgresql-16-pgvector

# Enable pgAudit (requires restart)
sudo sed -i "s/#shared_preload_libraries = ''/shared_preload_libraries = 'pgaudit'/" /etc/postgresql/16/main/postgresql.conf
sudo systemctl restart postgresql
```

### 1.2 Create Database and Roles

```bash
# As postgres superuser
sudo -u postgres psql <<'EOF'
CREATE DATABASE sage;
\c sage
\i schema/00_extensions.sql
\i schema/01_profiles.sql
\i schema/02_graph.sql
\i schema/03_semantic.sql
\i schema/04_episodic.sql
\i schema/05_feedback.sql
\i schema/06_migration_state.sql
\i schema/07_roles.sql
EOF

# Then restart PostgreSQL and run pgAudit setup
sudo systemctl restart postgresql
sudo -u postgres psql -d sage -f schema/02_pgaudit.sql
```

**Critical:** Schema files MUST run in order. `00_extensions.sql` creates roles before any table references them. `07_roles.sql` only does grants — roles already exist.

### 1.3 Verify Schema Deployment

```bash
# Check all tables exist with RLS
sudo -u postgres psql -d sage -c "
SELECT tablename, rowsecurity, forcerowsecurity
FROM pg_tables
WHERE schemaname = 'public'
ORDER BY tablename;
"

# Expected: All tables show rls=true, forcerowsecurity=true
```

---

## Phase 2: Server Deployment

### 2.1 Install Dependencies

```bash
cd src/
pip install -r requirements-server.txt
```

### 2.2 Configure Environment

```bash
cp .env.example .env
# Edit .env:
# SAGE_DSN=postgresql://sage_app:change_me@localhost:5432/sage
# SAGE_HOST=127.0.0.1
# SAGE_PORT=8744
```

### 2.3 Create First Profile (API Key)

```bash
python3 -c "
import uuid, argon2
ph = argon2.PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4)
key = str(uuid.uuid4()).replace('-', '')
hash = ph.hash(key)
prefix = key[:8]
print(f'API Key: {key}')
print(f'Prefix: {prefix}')
print(f'Hash: {hash}')
"

# Insert into PostgreSQL
sudo -u postgres psql -d sage -c "
INSERT INTO profiles (name, api_key_prefix, api_key_hash)
VALUES ('default', '<prefix>', '<hash>');
"
```

### 2.4 Run Server

```bash
# Development
uvicorn sage_mcp_server:app --host 127.0.0.1 --port 8744

# Production (with nginx TLS)
sudo cp config/sage_nginx.conf /etc/nginx/sites-available/sage
sudo ln -s /etc/nginx/sites-available/sage /etc/nginx/sites-enabled/
sudo systemctl restart nginx
sudo cp config/sage-mcp.service /etc/systemd/system/
sudo systemctl enable --now sage-mcp
```

### 2.5 Verify Server

```bash
curl -H "X-API-Key: <your-key>" http://localhost:8744/health
curl -H "X-API-Key: <your-key>" http://localhost:8744/api/v1/memory/search \
  -H "Content-Type: application/json" \
  -d '{"query": "test", "limit": 5}'
```

---

## Phase 3: Migration from v1.0 (SQLite)

### 3.1 Prerequisites

- SAGE v1.0 SQLite databases in `~/.hermes/sage/`
- PostgreSQL schema deployed (Phase 1)
- Server running (Phase 2)

### 3.2 Dry Run

```bash
export SAGE_DSN="postgresql://sage_app:change_me@localhost:5432/sage"
python3 src/sage_migrate.py --dry-run --profile default
```

### 3.3 Execute Migration

```bash
# Make SQLite read-only first
chmod 444 ~/.hermes/sage/*.db

# Run migration
python3 src/sage_migrate.py --profile default

# Check output for "CHECKSUM: ALL MATCH"
```

### 3.4 Verify Migration

```bash
# Row counts should match
sudo -u postgres psql -d sage -c "
SELECT 'nodes' as table, COUNT(*) FROM nodes
UNION ALL SELECT 'edges', COUNT(*) FROM edges
UNION ALL SELECT 'facts', COUNT(*) FROM facts
UNION ALL SELECT 'conversations', COUNT(*) FROM conversations
UNION ALL SELECT 'messages', COUNT(*) FROM messages;
"
```

---

## Phase 4: Hermes Integration

### 4.1 Ingest Existing Memories

```bash
# Ingest from Hermes state.db + §-delimited files
python3 src/hermes_ingest.py \
  --db ~/.hermes/state.db \
  --memories ~/.hermes/memory/user.md \
  --profile <profile_id>
```

### 4.2 Configure Hermes to Use SAGE

In Hermes config, set memory provider to PostgreSQL:
```yaml
memory:
  provider: sage_postgres
  dsn: postgresql://sage_app:change_me@localhost:5432/sage
  api_key: <your-key>
```

---

## Phase 5: Validation Gates

Run these before declaring production-ready:

```bash
cd tests/

# Gate 1: Schema correctness
python3 gate_01_schema_verify.py

# Gate 2: RLS isolation (creates test tenant, verifies no cross-read)
python3 gate_01_rls_isolation.py

# Gate 3: API key validation
python3 gate_02_api_key.py

# Gate 4: PITR restore test
bash gate_03_pitr_restore.sh

# Gate 5: Connection pool stress
python3 gate_04_connection_stress.py

# Gate 6: pgAudit logging
bash gate_05_pgaudit_e2e.sh

# Gate 7: Migration dry-run
bash gate_06_migration_dryrun.sh

# Gate 8: HNSW index performance
python3 gate_07_hnsw_perf.py

# Gate 9: Health probe
python3 gate_08_health_probe.py

# Gate 10: TLS validation
bash gate_09_tls_validate.sh
```

**Note:** Gates 1-10 are defined but not yet executed against a live PostgreSQL instance. They are the acceptance criteria for production.

---

## Known Issues & Blockers

| Issue | Status | Workaround |
|:---|:---|:---|
| No live PostgreSQL for integration tests | **BLOCKER** | Run `tests/` gates after deploying PostgreSQL |
| Lemonade model provider unreachable | External | Use Ollama Cloud for LLM Council |
| kimi-k2.7-code council member times out on large prompts | Known | Use smaller prompts (<1500 chars) or skip this member |

---

## Security Checklist

- [ ] `sage_app` role has NOBYPASSRLS
- [ ] `sage_app` role has NO SELECT on profiles (only EXECUTE on verify_api_key)
 [ ] `verify_api_key` is SECURITY DEFINER, owned by sage_schema_owner
- [ ] All tables have FORCE ROW LEVEL SECURITY
- [ ] All RLS policies use `NULLIF(current_setting(...), '')::UUID`
- [ ] `set_config('app.current_profile_id', ..., true)` called per transaction
- [ ] Argon2id parameters: time_cost=3, memory=65536, parallelism=4
- [ ] TLS 1.3 only, HSTS header in nginx
- [ ] pgAudit logging to rsyslog (not database table)
- [ ] Rate limiting via nginx (not application layer)

---

## Operational Runbooks

### Restart Server
```bash
sudo systemctl restart sage-mcp
sudo systemctl status sage-mcp
```

### Check RLS Status
```bash
sudo -u postgres psql -d sage -c "
SELECT tablename, rowsecurity, forcerowsecurity
FROM pg_tables WHERE schemaname = 'public';
"
```

### Add New Tenant
```bash
# Generate API key
python3 -c "import uuid; print(str(uuid.uuid4()).replace('-', ''))"

# Insert profile (as postgres superuser or via server admin endpoint)
sudo -u postgres psql -d sage -c "
INSERT INTO profiles (name, api_key_prefix, api_key_hash)
VALUES ('new-tenant', '<prefix>', '<argon2id-hash>');
"
```

### Backup
```bash
# PostgreSQL native backup
pg_dump -h localhost -U sage_schema_owner -d sage > sage_backup.sql

# For PITR: configure WAL archiving in postgresql.conf
# archive_command = 'cp %p /backups/wal/%f'
```

---

## Contact & Resources

- **Repository:** https://github.com/3s10/sage-postgres (private)
- **Council infrastructure:** ~/Desktop/llm-council
- **LLM Council restart:** See /tmp/handoff.md
- **Hermes state.db:** ~/.hermes/state.db (7 tables: agent_state, checkpoints, memory_metadata, memories, message_history, pending_skills, tool_calls)

---

## Council Review History

| Round | Focus | Verdict |
|:---|:---|:---|
| 1-6 | PRD v2.0-v2.6 | REJECT (structural issues) |
| 7-9 | PRD v2.7 | **APPROVE** |
| 10-11 | Code review Round 1-2 | REJECT (composite FKs, migration) |
| 12 | Code review Round 3 | False positive dismissed |
| 13-14 | Code review Round 4 | REJECT (indexes, comment syntax) |
| 15 | Code review Round 5 | **UNANIMOUS APPROVE** |

**Final council verdict:** All 3 members (glm-5.2, kimi-k2.7-code, qwen3-coder:480b) approved with zero remaining issues.
