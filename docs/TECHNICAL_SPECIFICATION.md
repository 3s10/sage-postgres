# SAGE v2.0 — Zero-Assumption Technical Documentation

## Table of Contents

1. [Architecture Overview](#architecture-overview)
2. [File Structure](#file-structure)
3. [Getting Started](#getting-started)
4. [Configuration](#configuration)
5. [API Reference](#api-reference)
6. [Database Schema](#database-schema)
7. [Security Model](#security-model)
8. [Migration Guide](#migration-guide)
9. [Validation Gates](#validation-gates)
10. [Troubleshooting](#troubleshooting)

---

## Architecture Overview

SAGE v2.0 is a PostgreSQL-based memory system for AI agents. It replaces the SQLite + NumPy brute-force vector search of v1.0 with PostgreSQL 16 + pgvector HNSW indexes + Row-Level Security (RLS).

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
├── README.md                    # Project overview
├── LICENSE                      # MIT
├── .env.example                 # Environment variable template
│
├── schema/                      # PostgreSQL DDL (buildable)
│   ├── 00_extensions.sql        # pgvector, uuid-ossp
│   ├── 01_profiles.sql            # Tenant profiles + API keys
│   ├── 02_graph.sql             # Nodes, edges
│   ├── 03_semantic.sql          # Facts, embeddings
│   ├── 04_episodic.sql          # Conversations, messages, attachments
│   ├── 05_feedback.sql          # Feedback table
│   ├── 06_migration_state.sql   # Checkpoint tracking
│   ├── 07_roles.sql             # Roles, functions, RLS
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
│   ├── gate_02_rls_isolation.py
│   ├── gate_03_api_key.py
│   ├── gate_04_pitr_restore.sh
│   ├── gate_05_connection_stress.py
│   ├── gate_06_pgaudit_e2e.sh
│   ├── gate_07_migration_dryrun.sh
│   ├── gate_08_hnsw_perf.py
│   ├── gate_09_health_probe.py
│   ├── gate_10_tls_validate.sh
│   ├── gate_11_hermes_ingest.py
│   ├── gate_12_rls_bypass.py
│   ├── gate_13_rollback.py
│   ├── gate_14_message_order.py
│   └── gate_15_promotion.py
│
└── docs/                        # Documentation
    ├── PRD-v2.2.md             # Full product requirements
    ├── TECHNICAL_SPECIFICATION.md # This document
    └── MIGRATION.md             # Cutover runbook
```

---

## Getting Started

### Prerequisites

| Component | Version | Purpose |
|:---|:---|:---|
| PostgreSQL | 16+ | Database |
| pgvector | 0.7+ | Vector extension |
| pgAudit | 16+ | Audit extension |
| Python | 3.10+ | Server runtime |
| nginx | 1.24+ | TLS termination |
| systemd | -- | Service management |

### Step-by-Step Setup

```bash
# 1. Install PostgreSQL 16 + extensions
sudo apt-get install postgresql-16 postgresql-contrib-16
# Build pgvector from source (see pgvector docs)

# 2. Configure pgAudit in postgresql.conf
# shared_preload_libraries = 'pgaudit'
# pgaudit.log = 'write, ddl'
# log_destination = 'syslog'
# sudo systemctl restart postgresql

# 3. Create database and user
sudo -u postgres psql -c "CREATE DATABASE sage;"
sudo -u postgres psql -c "CREATE USER sage_app WITH PASSWORD 'change_me';"
sudo -u postgres psql -c "GRANT ALL PRIVILEGES ON DATABASE sage TO sage_app;"

# 4. Deploy schema
cd schema
bash deploy_schema.sh "postgresql://sage_app:change_me@localhost/sage"

# 5. Install server dependencies
pip install -r src/requirements-server.txt

# 6. Create .env file
cp .env.example .env
# Edit .env with your DSN and API key

# 7. Start server
uvicorn src.sage_mcp_server:app --host 127.0.0.1 --port 8744

# 8. Configure nginx
sudo cp config/sage_nginx.conf /etc/nginx/conf.d/
sudo nginx -t && sudo systemctl reload nginx

# 9. Enable systemd service
sudo cp config/sage-mcp.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now sage-mcp
```

---

## Configuration

### Environment Variables

| Variable | Default | Required | Description |
|:---|:---|:---|:---|
| SAGE_DSN | `postgresql://sage_app@localhost/sage` | Yes | PostgreSQL connection string |
| SAGE_HOST | `127.0.0.1` | No | Uvicorn bind host |
| SAGE_PORT | `8744` | No | Uvicorn bind port |
| SAGE_WORKERS | `1` | No | Uvicorn worker processes |
| SAGE_RATE_LIMIT_RPM | `1000` | No | Per-profile rate limit |
| SAGE_LOG_LEVEL | `INFO` | No | Logging level |
| SAGE_ENV | `development` | No | Environment name |

### Generating an API Key

```python
import secrets
from argon2 import PasswordHasher

ph = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4)
prefix = "sage_" + secrets.token_hex(4)  # 8 chars after prefix
secret = secrets.token_hex(24)  # 48 chars
api_key = prefix + secret  # 56 chars total
api_key_hash = ph.hash(api_key)

# Store: prefix, hash in profiles table
# Give client: the full api_key
```

---

## API Reference

### Authentication

All endpoints (except /health, /ready) require:
```
Authorization: Bearer <api_key>
```

### Endpoints

| Method | Path | Description |
|:---|:---|:---|
| GET | /health | Liveness probe |
| GET | /ready | Readiness probe |
| POST | /api/v1/memory/search | Semantic NN search |
| POST | /api/v1/memory/store | Store single fact |
| POST | /api/v1/memory/batch_store | Store up to 100 facts |
| GET | /api/v1/memory/retrieve/{fact_id} | Retrieve fact |
| DELETE | /api/v1/memory/facts/{fact_id} | Delete fact |
| POST | /api/v1/memory/context | Multi-turn context |
| POST | /api/v1/memory/feedback | Submit feedback |
| POST | /api/v1/conversations | Create conversation |
| GET | /api/v1/conversations/{id}/messages | Paginated messages |
| POST | /api/v1/conversations/{id}/messages | Append message |
| POST | /api/v1/conversations/{id}/attachments | Upload attachment |

### Example: Search

```bash
curl -X POST http://localhost:8743/api/v1/memory/search \
  -H "Authorization: Bearer sage_a1b2c3d4..." \
  -H "Content-Type: application/json" \
  -d '{
    "embedding": [0.1, 0.2, ... 384 dims ...],
    "top_k": 5,
    "fact_type": "agent_memory"
  }'
```

### Response Format

```json
{
  "fact_id": "550e8400-e29b-41d4-a716-446655440000",
  "text": "User prefers dark mode UI",
  "similarity": 0.9234,
  "fact_type": "agent_memory",
  "source": "MEMORY.md"
}
```

---

## Database Schema

### Core Tables

| Table | Purpose | Key Columns |
|:---|:---|:---|
| profiles | Tenant isolation | id, api_key_hash, api_key_prefix |
| nodes | Graph entities | id, profile_id, node_type, label |
| edges | Relationships | id, profile_id, from_node_id, to_node_id |
| facts | Semantic knowledge | id, profile_id, text, text_hash |
| fact_embeddings_384 | Vector embeddings | fact_id, profile_id, embedding VECTOR(384) |
| conversations | Episodic sessions | id, hermes_session_id, profile_id |
| messages | Conversation turns | id, conversation_id, sequence_number |
| message_attachments | Binary data | id, message_id, content_type, sha256 |
| feedback | Retrieval quality | id, profile_id, query, rating |
| migration_state | Checkpoint tracking | store, version, last_checkpoint |

### Schema Build Order (Critical)

Files MUST be executed in this exact order. Role creation happens in `00_extensions.sql`, so roles exist before `07_roles.sql` references them.

```
00_extensions.sql  → Create roles + extensions FIRST
01_profiles.sql    → Tenant table (roles already exist)
02_graph.sql       → Nodes, edges
03_semantic.sql    → Facts, embeddings
04_episodic.sql    → Conversations, messages, attachments
05_feedback.sql    → Feedback
06_migration_state.sql → Checkpoint tracking
07_roles.sql       → Grants on existing tables
02_pgaudit.sql     → Post-restart (requires PostgreSQL restart)
```

**Failure modes if order is wrong:**
- Running `01_profiles.sql` before `00_extensions.sql`: `ERROR: role "sage_app" does not exist`
- Running `07_roles.sql` before tables exist: `ERROR: relation "nodes" does not exist`
- Running `02_pgaudit.sql` without restart: `ERROR: extension "pgaudit" is not available`

### Composite Foreign Key Pattern

Every parent table referenced by composite FKs MUST have `UNIQUE(id, profile_id)`:

```sql
-- Parent tables (must have UNIQUE for composite FKs)
CREATE TABLE nodes (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    profile_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    ...,
    UNIQUE(id, profile_id)  -- REQUIRED for composite FK from edges
);

-- Child tables use composite FKs including profile_id
CREATE TABLE edges (
    ...,
    from_node_id UUID NOT NULL,
    profile_id UUID NOT NULL,
    ...,
    FOREIGN KEY (from_node_id, profile_id) REFERENCES nodes(id, profile_id) ON DELETE CASCADE
);
```

This pattern appears in: `edges → nodes`, `messages → conversations`, `message_attachments → messages`, `fact_embeddings_384 → facts`, `feedback → facts/conversations/messages`.

### Indexes

| Index | Table | Type | Purpose |
|:---|:---|:---|:---|
| idx_fact_embeddings_384_hnsw | fact_embeddings_384 | HNSW | NN search |
## Security Model

### Tenant Isolation (RLS)

Every data table has Row-Level Security enforced:

```sql
-- Example policy on nodes table
CREATE POLICY nodes_rls ON nodes FOR ALL
    USING (profile_id = NULLIF(current_setting('app.current_profile_id', true), '')::UUID)
    WITH CHECK (profile_id = NULLIF(current_setting('app.current_profile_id', true), '')::UUID);
```

The `app.current_profile_id` setting is scoped to the current transaction via `SELECT set_config('app.current_profile_id', <id>, true)` — the `true` parameter means the setting is local to the transaction and automatically reverts on COMMIT or ROLLBACK. This is semantically equivalent to `SET LOCAL` but works with parameterized queries (Council Round 13 fix).

**Important:** `set_config(..., true)` MUST be called inside an explicit transaction block. The FastAPI `db_transaction()` context manager handles this automatically.

### Composite Foreign Keys and Tenant Isolation

Every child table uses composite foreign keys that include `profile_id`:

```sql
-- Example: edges references nodes with tenant isolation
FOREIGN KEY (from_node_id, profile_id) REFERENCES nodes(id, profile_id) ON DELETE CASCADE,
FOREIGN KEY (to_node_id, profile_id) REFERENCES nodes(id, profile_id) ON DELETE CASCADE
```

This ensures that an edge can only connect nodes that belong to the same tenant. The parent tables (`nodes`, `conversations`, `messages`) each have `UNIQUE(id, profile_id)` constraints to support these composite FKs.

### API Key Verification Flow

```
1. Client sends X-API-Key: <prefix>.<secret>
2. Server extracts prefix (first 8 chars) and queries verify_api_key(prefix)
3. verify_api_key returns (profile_id, api_key_hash) — SECURITY DEFINER
4. Server verifies Argon2id hash LOCALLY in Python (NOT in SQL)
5. If valid: SET LOCAL app.current_profile_id = profile_id
6. If invalid: HTTP 401
```

**Critical:** `verify_api_key` returns the stored hash for app-layer verification. It NEVER returns `true`/`false` or performs the hash check inside PostgreSQL.

### Threat Mitigations

| Threat | Mitigation |
|:---|:---|
| Tenant spoofing | profile_id derived from API key, never from request body |
| API key brute force | Argon2id slow hash (time_cost=3, memory=64MB) |
| SQL injection | All queries parameterized; no dynamic identifiers |
| Cross-tenant read | RLS + FORCE ROW LEVEL SECURITY |
| Audit tampering | pgAudit → rsyslog → external SIEM |
| TLS downgrade | TLS 1.3 only, HSTS header |
| Memory DoS | Request body limits, rate limiting, connection timeouts |

---
### Authentication Flow

```
Client → Bearer token
  → Extract prefix (8 chars) + secret (48 chars)
  → Query verify_api_key(prefix) → profile_id, hash
  → Argon2id.verify(hash, token)
  → SET LOCAL app.current_profile_id = profile_id
  → All queries filtered by RLS
```

---

## Migration Guide

### SQLite → PostgreSQL

```bash
# Dry run first
python src/sage_migrate.py --dry-run --profile default

# Live migration
python src/sage_migrate.py --profile default
```

### Hermes Memory Ingestion

```bash
# Backup Hermes state.db first (automatic)
python src/hermes_ingest.py \
  --hermes-db ~/.hermes/state.db \
  --memories-dir ~/.hermes/memories \
  --profile-id abc-123 \
  --dsn postgresql://sage_app:***@localhost/sage
```

### Cutover Procedure

1. **T-3 days:** Provision staging + production PostgreSQL
2. **T-2 days:** Deploy schema, run Gates 1–6
3. **T-1 day:** Run dry-run migration on staging
4. **T-1 day:** Run sage_migrate.py + hermes_ingest.py on staging
5. **T-1 day:** Run Gates 8–14 on staging
6. **T-0:** Hermes shutdown, SQLite `.backup` snapshot
7. **T+0:** Run migration on production
8. **T+1:** Run Gates 8–14 on production
9. **T+2:** Switch Hermes config, restart
10. **T+3:** Gate 15 (promotion health check)

### Rollback

If ANY gate fails post-promotion:
1. Hermes config reverts to SQLite
2. Hermes restarts (SQLite untouched)
3. PostgreSQL data preserved for forensic analysis
4. Fix issue, re-run from T-0

---

## Validation Gates

All 15 gates must pass before production deployment.

| # | Gate | What It Tests |
|:---|:---|:---|
| 1 | Schema Verification | All tables, indexes, extensions exist |
| 2 | RLS Isolation | Tenant A cannot read Tenant B data |
| 3 | API Key Flow | Argon2id authentication works end-to-end |
| 4 | PITR Restore | Point-in-time recovery with pgBackRest |
| 5 | Connection Stress | 50 concurrent connections without errors |
| 6 | pgAudit E2E | Audit events reach external SIEM |
| 7 | Migration Dry-Run | Row counts + checksums match before migration |
| 8 | HNSW Performance | 100k facts, top-5 search <50ms |
| 9 | Health Probe | /health responds <100ms |
| 10 | TLS Validation | Hostname + cert expiry >30 days |
| 11 | Hermes Ingestion | Sessions, messages, memories imported |
| 12 | RLS Bypass Detection | Cross-tenant reads blocked |
| 13 | Rollback Idempotency | Re-running migration does not duplicate |
| 14 | Message Order Fidelity | SAGE order matches Hermes source order |
| 15 | Promotion Health | Live traffic healthy post-switch |

Run all gates:
```bash
python tests/run_all_gates.py
```

---

## Troubleshooting

### "Connection refused" from Hermes

Check:
1. PostgreSQL running: `sudo systemctl status postgresql`
2. SAGE server running: `sudo systemctl status sage-mcp`
3. nginx running: `sudo systemctl status nginx`
4. Firewall: `sudo ufw allow 8743`

### "Extension not found"

pgvector must be built and installed. See pgvector documentation.
pgAudit requires `shared_preload_libraries = 'pgaudit'` in postgresql.conf.

### "RLS bypass detected"

Check:
1. FORCE ROW LEVEL SECURITY is enabled on all tables
2. `app.current_profile_id` is set per transaction
3. `verify_api_key()` returns correct profile_id

### "Migration failed: duplicate key"

The migration uses `ON CONFLICT` upsert. If this fails:
1. Check `migration_state` for partial checkpoint
2. Clear checkpoint and retry: `DELETE FROM migration_state WHERE store = '...'`
3. Re-run with `--dry-run` first

### Performance issues

1. Run `VACUUM ANALYZE` after large imports
2. Check HNSW index: `SELECT * FROM pg_indexes WHERE indexname LIKE 'idx_fact_embeddings%'`
3. Monitor connection pool: `SELECT count(*) FROM pg_stat_activity WHERE application_name = 'sage_mcp'`

---

## Contact

- Repository: https://github.com/3s10/sage-postgres
- Issues: https://github.com/3s10/sage-postgres/issues
- Private repo access: Contact repository owner

## License

MIT License — see LICENSE file.
