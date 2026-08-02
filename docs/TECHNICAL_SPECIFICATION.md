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

**Related:** [DEPLOYMENT.md](DEPLOYMENT.md) · [OPERATIONS.md](OPERATIONS.md) · [ROADMAP.md](../ROADMAP.md)

---

## Architecture Overview

SAGE v2.0 is a PostgreSQL-based **centralized memory service** for AI agents. Multiple agent instances on different VMs connect over HTTPS to one server and share memory when configured with the same profile (API key).

```
┌─────────────────────────────────────────────────────────────────────────┐
│  Linux server (e.g. Xeon 6500, 10GbE) — sage-server VM                │
│                                                                         │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐                  │
│  │ hermes-main  │  │ agent VM #2  │  │ agent VM #3  │                  │
│  │ (sibling VM) │  │              │  │              │                  │
│  └──────┬───────┘  └──────┬───────┘  └──────┬───────┘                  │
│         │                 │                 │                          │
│         └─────────────────┼─────────────────┘                          │
│                           │ HTTPS :8743 (TLS)                            │
│                      ┌────▼────┐                                         │
│                      │ nginx   │                                         │
│                      └────┬────┘                                         │
│                      ┌────▼────┐                                         │
│                      │ FastAPI │  :8744 loopback                         │
│                      └────┬────┘                                         │
│                      ┌────▼──────────────┐                              │
│                      │ PostgreSQL 16     │  :5432 localhost only        │
│                      │ + pgvector HNSW   │                              │
│                      │ + pgAudit         │                              │
│                      └───────────────────┘                              │
└─────────────────────────────────────────────────────────────────────────┘
```

**Deploy on the server VM only.** See **`DEPLOYMENT.md`** for install steps. Agents never connect to PostgreSQL directly.

### Multi-Agent Memory Model

| Goal | Configuration |
|:---|:---|
| Shared memory across agents | One `profiles` row, one API key, all agents use it |
| Isolated memory | Separate profiles and API keys |
| Track which agent wrote a fact | Set `source` and `metadata.agent_id` on store calls |

RLS scopes all data to `profile_id`. There is no built-in agent registry in v2.0 — see **`OPERATIONS.md`** for recommended heartbeat feature.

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
├── tests/                       # Validation gate scripts (gate_00–gate_09 + run_all_gates.py)
│   ├── gate_00_ddl_deploy.sh
│   ├── gate_01_schema_verify.py
│   ├── gate_02_rls_isolation.py
│   ├── gate_03_api_key.py
│   ├── gate_04_connection_stress.py
│   ├── gate_05_pgaudit_e2e.sh
│   ├── gate_06_migration_dryrun.sh
│   ├── gate_07_hnsw_perf.py
│   ├── gate_08_health_probe.py
│   ├── gate_09_tls_validate.sh
│   └── run_all_gates.py
│
└── docs/                        # Documentation
    ├── PRD-v2.2.md             # Full product requirements
    ├── TECHNICAL_SPECIFICATION.md # This document
    └── MIGRATION.md             # Cutover runbook
```

---

## Getting Started

**Install on a dedicated Linux server VM**, not a developer machine. Full procedure: **`DEPLOYMENT.md`**. Completion checklist: **`ROADMAP.md`**.

### Prerequisites

| Component | Version | Purpose |
|:---|:---|:---|
| PostgreSQL | 16+ | Database (sage-server VM only) |
| pgvector | 0.7+ | Vector extension |
| pgAudit | 16+ | Audit extension |
| Python | 3.10+ | Server runtime |
| nginx | 1.24+ | TLS termination |
| systemd | -- | Service management |

### Step-by-Step Setup (summary)

```bash
# On sage-server VM — see DEPLOYMENT.md for full detail

# 1. Install PostgreSQL 16 + pgvector + pgAudit
sudo apt install postgresql-16 postgresql-16-pgvector postgresql-16-pgaudit nginx

# 2. Enable pgAudit in postgresql.conf, restart PostgreSQL

# 3. Deploy schema (roles created in 00_extensions.sql)
bash schema/deploy_schema.sh "postgresql://postgres@localhost/sage"
psql -d sage -f schema/02_pgaudit.sql

# 4. Install server + create profile (DEPLOYMENT.md §5–6)
python3 -m venv /opt/sage-mcp/.venv
.venv/bin/pip install -r src/requirements-server.txt

# 5. systemd + nginx TLS
sudo cp config/sage-mcp.service /etc/systemd/system/
sudo cp config/sage_nginx.conf /etc/nginx/conf.d/sage-mcp.conf
sudo systemctl enable --now sage-mcp nginx

# 6. Validation gates (must PASS)
.venv/bin/python tests/run_all_gates.py
```

---

## Configuration

### Environment Variables

| Variable | Default | Required | Description |
|:---|:---|:---|:---|
| SAGE_DSN | `postgresql://sage_app@localhost/sage` | Yes | PostgreSQL connection string |
| SAGE_MIGRATE_DSN | — | For migration | Migrator role DSN |
| SAGE_HOST | `127.0.0.1` | No | Uvicorn bind host (keep loopback; nginx faces agents) |
| SAGE_PORT | `8744` | No | Uvicorn bind port |
| SAGE_WORKERS | `1` | No | Uvicorn worker processes |
| SAGE_RATE_LIMIT_RPM | `1000` | No | Per-profile rate limit |
| SAGE_LOG_LEVEL | `INFO` | No | Logging level |
| SAGE_ENV | `development` | No | Environment name |
| SAGE_PII_POLICY | `reject` | No | `reject` \| `redact` \| `off` — scan store/message text for PII |

### Generating an API Key

```python
import secrets, uuid
from argon2 import PasswordHasher

ph = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4)
profile_id = uuid.uuid4()
api_key = secrets.token_hex(32)       # 64 hex chars total
prefix = api_key[:16]                 # first 16 chars indexed for lookup
api_key_hash = ph.hash(api_key)

# INSERT into profiles (id, name, api_key_prefix, api_key_hash)
# Distribute api_key to agent VMs via secrets manager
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
| POST | /api/v1/memory/context | Layered, budgeted context assembly (see below) |
| POST | /api/v1/memory/feedback | Submit feedback |
| GET | /api/v1/profile/doc | Profile doc (L3) alone — TTL-cacheable |
| GET | /api/v1/topics | Active topic tracks (L2), summaries only |
| GET | /api/v1/topics/{topic_id} | One track's full narrative + record ids |
| GET | /api/v1/inspect | Read-only HTML memory inspector (R7-C3) |
| POST | /api/v1/conversations | Create conversation |
| POST | /api/v1/conversations/ensure | Idempotent conversation for a Hermes session |
| GET | /api/v1/conversations/{id}/messages | Paginated messages |
| POST | /api/v1/conversations/{id}/messages | Append message |
| POST | /api/v1/conversations/{id}/messages/{message_id}/attachments | Upload attachment |
| GET | /api/v1/stats | Per-profile store statistics |

### Context Assembly (`POST /api/v1/memory/context`)

The memory pyramid is assembled in **one transaction** and capped at a character budget.
Layers are filled highest-first:

```
profile (L3)  worker-maintained user summary       profiles.profile_doc
topics  (L2)  active topic-track summaries         topic_tracks
facts   (L1)  retrieved typed records              facts + fact_embeddings_384
messages(L0)  raw episodic tail, chronological     messages
```

**Request** — every field below is optional; a body carrying only `embedding` is valid and
returns all four layers at the default budget.

| Field | Type | Default | Notes |
|:---|:---|:---|:---|
| `embedding` | float[384] | *required* | must be finite and non-zero |
| `query` | string | `null` | enables the FTS arm when `SAGE_HYBRID_SEARCH=on` |
| `top_k` | int 1–50 | `5` | facts requested before budgeting |
| `conversation_id` | uuid | `null` | scopes the message tail to one conversation |
| `budget_chars` | int 0–200000 | `8000` | **`0` = uncapped** |
| `include_layers` | string[] | all four | unknown names → 422 |
| `recent_messages` | int 0–50 | `20` | message tail depth before budgeting |

**Response**

```json
{
  "content_trust": { "facts": "stored_untrusted", "messages": "stored_untrusted" },
  "budget":  { "limit_chars": 8000, "used_chars": 5312, "dropped": { "messages": 11 } },
  "profile": { "text": "...", "updated_at": "2026-08-01T09:12:44Z", "truncated": false },
  "topics":  [ { "id": "...", "title": "...", "summary": "...", "updated_at": "..." } ],
  "facts":   [ { "fact_id": "...", "text": "...", "distance": 0.21, "score": 0.79,
                 "fact_type": "preference", "source": "consolidate" } ],
  "messages":[ { "message_id": "...", "role": "user", "content": "...",
                 "sequence_number": 41, "session_id": "..." } ]
}
```

**Reading the response.** A layer **absent** was not requested. A layer **present but short**
lost items to the budget, and the count is in `budget.dropped`. These are different signals and
must not be conflated.

**Budget mechanics.** Each layer takes what it needs and passes the remainder down, so raw
messages yield first — they are the only layer a caller can cheaply re-fetch via
`GET /api/v1/conversations/{id}/messages`. List layers (`topics`, `facts`, `messages`) drop
**whole items**; a partial fact reads as complete to the model but may have lost its qualifier.
The profile doc is the one layer truncated mid-value (with a marker and `truncated: true`),
because dropping it whole would discard the highest-value block.

Because each list is supplied in priority order, the right items yield: worst-ranked facts,
stalest topics, oldest messages.

**Character counts, not tokens.** The server has no tokenizer and must not load one. Characters
are a stable over-estimate; callers needing exact token accounting apply a second pass, as the
bundled Hermes client does with `PREFETCH_TOTAL_BUDGET`.

**Observability.** A non-empty `budget.dropped` also logs at WARNING — see the recall telemetry
section of `docs/OPERATIONS.md`.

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
  "distance": 0.0766,
  "score": 0.9234,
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
| idx_fact_embeddings_profile | fact_embeddings_384 | btree | Tenant-scoped embedding scans |
| idx_profiles_api_key_prefix | profiles | btree | API key prefix lookup |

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
1. Client sends Authorization: Bearer <api_key>
2. Server extracts prefix (first 16 chars) and queries verify_api_key(prefix)
3. verify_api_key returns (profile_id, api_key_hash) — SECURITY DEFINER
4. Server verifies Argon2id hash LOCALLY in Python (NOT in SQL)
5. If valid: set_config('app.current_profile_id', profile_id, true) inside transaction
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
| PII / customer data in shared memory | `SAGE_PII_POLICY=reject`, profile separation — **`DATA_GOVERNANCE.md`** |

---
### Authentication Flow

```
Client → Bearer token
  → Extract prefix (16 chars) + secret
  → Query verify_api_key(prefix) → profile_id, hash
  → Argon2id.verify(hash, token)
  → set_config('app.current_profile_id', profile_id, true)
  → All queries filtered by RLS
```

---

## Migration Guide

### SQLite → PostgreSQL

```bash
python3 src/sage_migrate.py --dry-run --sage-dir ~/.hermes/sage --profile <uuid>
python3 src/sage_migrate.py --sage-dir ~/.hermes/sage --profile <uuid>
```

### Hermes Memory Ingestion

Run on **sage-server** (or jump host with network access to PostgreSQL):

```bash
python3 src/hermes_ingest.py \
  --db /path/to/state.db \
  --memories /path/to/memory/user.md \
  --profile <profile-uuid> \
  --dsn postgresql://sage_app:***@localhost/sage
```

### Cutover Procedure

1. **T-3 days:** Provision sage-server VM; deploy schema; run Gates 0–2
2. **T-2 days:** Deploy API + TLS; run Gates 3, 8, 9
3. **T-1 day:** Staging migration dry-run + ingest (if v1 data)
4. **T-0:** Point one agent VM at SAGE; verify shared read/write
5. **T+0:** Point remaining agent VMs; run Gate 4 (stress)
6. **T+1:** Full gate suite on production; enable monitoring (`OPERATIONS.md`)
7. **T+2:** Decommission v1 SQLite on agents (keep backup 30 days)

### Rollback

If ANY gate fails post-promotion:
1. Revert Hermes config on agent VMs to local SQLite
2. Restart agents (SQLite untouched if preserved)
3. PostgreSQL data preserved for forensic analysis
4. Fix issue, re-run from staging

---

## Validation Gates

Ten gates (`gate_00`–`gate_09`) plus orchestrator. Gates skip when PostgreSQL/server is unavailable.

| # | Gate | What It Tests |
|:---|:---|:---|
| 0 | DDL Deploy | Ordered schema deploy + verify_schema.sql |
| 1 | Schema Verification | Tables, indexes, FORCE RLS |
| 2 | RLS Isolation | Tenant A cannot read Tenant B |
| 3 | API Key Flow | Bearer auth on protected endpoints |
| 4 | Connection Stress | Concurrent connections |
| 5 | pgAudit E2E | Audit pipeline (manual SIEM) |
| 6 | Migration Dry-Run | sage_migrate.py --dry-run |
| 7 | HNSW Performance | Vector query smoke test |
| 8 | Health Probe | /health and /ready |
| 9 | TLS Validation | Certificate sanity |

Run all gates on **sage-server** (gates skip only when dependencies are missing — production requires PASS):

```bash
python3 -m venv .venv
.venv/bin/pip install -r src/requirements-server.txt -r src/requirements-migrate.txt requests
export SAGE_DSN="postgresql://sage_app:***@localhost/sage"
export SAGE_API_KEY="<api-key>"
.venv/bin/python tests/run_all_gates.py
```

Ongoing maintenance checks: **`OPERATIONS.md`**.

---

## Troubleshooting

### "Connection refused" from agent VM

Check on **sage-server**:
1. PostgreSQL: `sudo systemctl status postgresql`
2. SAGE API: `sudo systemctl status sage-mcp`
3. nginx: `sudo systemctl status nginx`
4. Firewall: `8743/tcp` allowed from agent subnet; **5432 not exposed**

Check from **agent VM**:
```bash
curl -k https://<sage-server-ip>:8743/health
```

### "Extension not found"

pgvector must be built and installed. See pgvector documentation.
pgAudit requires `shared_preload_libraries = 'pgaudit'` in postgresql.conf.

### "Tenant context missing / RLS empty result"

Check:
1. FORCE ROW LEVEL SECURITY is enabled on all tables
2. `app.current_profile_id` is set per transaction via `set_config(..., true)`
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
