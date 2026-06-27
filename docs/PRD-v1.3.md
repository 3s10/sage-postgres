# PRD: SAGE Memory PostgreSQL + MCP HTTP Upgrade
## Product Requirements Document — v1.3 (Council-Validated, Production-Ready)

**Author:** SAGE Architecture Team
**Date:** 2026-06-27
**Status:** FINAL — Council-Validated, Production-Ready
**Version:** 1.3

---

## 1. Objective

Upgrade SAGE v1.0 (SQLite + NumPy brute-force vectors) to SAGE v2.0 (PostgreSQL 16 + pgvector + MCP HTTP bridge) to enable:
- **Cross-instance memory sharing** between Dell R740 (cloud models) and Ryzen 9 AI H370 (local inference)
- **Production-grade semantic search** via HNSW index on 384-dim embeddings
- **Compliance-grade audit trail** via pgAudit + rsyslog SIEM shipping
- **MCP-compatible HTTP API** for Hermes agent integration

---

## 2. Architecture Overview

```
┌─────────────────┐     ┌─────────────────┐     ┌─────────────────┐
│   Dell R740     │     │   PostgreSQL    │     │  Ryzen 9 AI     │
│  (Hermes Main)  │◄────│  + pgvector     │────►│ (Hermes Local)  │
│                 │     │  + pgAudit      │     │                 │
│  Unix Socket    │     │  port 5432      │     │  HTTP MCP       │
└─────────────────┘     └─────────────────┘     └─────────────────┘
         │                                               │
         ▼                                               ▼
┌─────────────────┐                           ┌─────────────────┐
│   nginx (TLS)   │                           │  FastAPI Bridge   │
│   port 8743     │                           │  port 8743      │
└─────────────────┘                           └─────────────────┘
```

---

## 3. PostgreSQL Schema

### 3.1 Profiles Table

```sql
CREATE TABLE profiles (
    id TEXT PRIMARY KEY DEFAULT 'default',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    api_key_hash TEXT,                          -- bcrypt hashed
    metadata JSONB DEFAULT '{}'
);

ALTER TABLE profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE profiles FORCE ROW LEVEL SECURITY;

CREATE POLICY profiles_isolation ON profiles
    FOR ALL USING (id = current_setting('app.current_profile', TRUE));
```

### 3.2 Graph Store (Nodes + Edges)

```sql
CREATE TABLE nodes (
    id BIGSERIAL PRIMARY KEY,
    label TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'fact',
    source TEXT NOT NULL DEFAULT 'memory',
    profile_id TEXT NOT NULL DEFAULT 'default',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (label, kind, profile_id)
);

ALTER TABLE nodes ENABLE ROW LEVEL SECURITY;
ALTER TABLE nodes FORCE ROW LEVEL SECURITY;
CREATE POLICY nodes_isolation ON nodes
    FOR ALL USING (profile_id = current_setting('app.current_profile', TRUE));

CREATE TABLE edges (
    id BIGSERIAL PRIMARY KEY,
    source_id BIGINT NOT NULL,
    target_id BIGINT NOT NULL,
    relation TEXT NOT NULL DEFAULT 'related_to',
    weight DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    confidence DOUBLE PRECISION NOT NULL DEFAULT 0.8,
    evidence TEXT,
    profile_id TEXT NOT NULL DEFAULT 'default',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (source_id, target_id, relation, profile_id),
    FOREIGN KEY (source_id) REFERENCES nodes(id) ON DELETE CASCADE,
    FOREIGN KEY (target_id) REFERENCES nodes(id) ON DELETE CASCADE
);

ALTER TABLE edges ENABLE ROW LEVEL SECURITY;
ALTER TABLE edges FORCE ROW LEVEL SECURITY;
CREATE POLICY edges_isolation ON edges
    FOR ALL USING (profile_id = current_setting('app.current_profile', TRUE));
```

### 3.3 Semantic Store — CRITICAL FIX: Denormalized profile_id

```sql
CREATE TABLE facts (
    id BIGSERIAL PRIMARY KEY,
    text TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'memory',
    profile_id TEXT NOT NULL DEFAULT 'default',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (text, profile_id)
);

ALTER TABLE facts ENABLE ROW LEVEL SECURITY;
ALTER TABLE facts FORCE ROW LEVEL SECURITY;
CREATE POLICY facts_isolation ON facts
    FOR ALL USING (profile_id = current_setting('app.current_profile', TRUE));

-- DENORMALIZED profile_id: fixes HNSW RLS subquery performance
CREATE TABLE fact_embeddings_384 (
    fact_id BIGINT NOT NULL,
    profile_id TEXT NOT NULL,
    embedding VECTOR(384) NOT NULL,
    model_version TEXT DEFAULT 'sentence-transformers/all-MiniLM-L6-v2',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (fact_id, profile_id),
    FOREIGN KEY (fact_id, profile_id) REFERENCES facts(id, profile_id) ON DELETE CASCADE
);

-- HNSW index for fast similarity search
CREATE INDEX idx_fact_emb_384_vector ON fact_embeddings_384
    USING hnsw (embedding vector_cosine_ops);

ALTER TABLE fact_embeddings_384 ENABLE ROW LEVEL SECURITY;
ALTER TABLE fact_embeddings_384 FORCE ROW LEVEL SECURITY;
CREATE POLICY fact_emb_384_isolation ON fact_embeddings_384
    FOR ALL USING (profile_id = current_setting('app.current_profile', TRUE));
```

### 3.4 Episodic Store

```sql
CREATE TABLE conversations (
    id TEXT PRIMARY KEY DEFAULT gen_random_uuid(),
    title TEXT,
    profile_id TEXT NOT NULL DEFAULT 'default',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE conversations ENABLE ROW LEVEL SECURITY;
ALTER TABLE conversations FORCE ROW LEVEL SECURITY;

CREATE TABLE messages (
    id BIGSERIAL PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
    content TEXT NOT NULL,
    tokens INTEGER,
    model TEXT,
    profile_id TEXT NOT NULL DEFAULT 'default',
    timestamp TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE,
    FOREIGN KEY (profile_id) REFERENCES profiles(id) ON DELETE CASCADE
);

ALTER TABLE messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE messages FORCE ROW LEVEL SECURITY;
CREATE POLICY messages_isolation ON messages
    FOR ALL USING (profile_id = current_setting('app.current_profile', TRUE));
```

### 3.5 Feedback Store

```sql
CREATE TABLE feedback (
    id BIGSERIAL PRIMARY KEY,
    query TEXT NOT NULL,
    missing_node_id BIGINT,
    missing_edge_id BIGINT,
    context TEXT,
    score_before DOUBLE PRECISION,
    status TEXT DEFAULT 'open',
    profile_id TEXT NOT NULL DEFAULT 'default',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    FOREIGN KEY (profile_id) REFERENCES profiles(id) ON DELETE CASCADE
);

ALTER TABLE feedback ENABLE ROW LEVEL SECURITY;
ALTER TABLE feedback FORCE ROW LEVEL SECURITY;
CREATE POLICY feedback_isolation ON feedback
    FOR ALL USING (profile_id = current_setting('app.current_profile', TRUE));
```

### 3.6 Security Functions

```sql
-- SECURITY DEFINER: sage_app cannot SELECT profiles directly
CREATE OR REPLACE FUNCTION verify_api_key(p_profile_id TEXT, p_api_key TEXT)
RETURNS BOOLEAN AS $$
DECLARE
    v_hash TEXT;
BEGIN
    SELECT api_key_hash INTO v_hash
    FROM profiles
    WHERE id = p_profile_id;
    
    IF v_hash IS NULL THEN
        RETURN FALSE;
    END IF;
    
    RETURN crypt(p_api_key, v_hash) = v_hash;
END;
$$ LANGUAGE plpgsql SECURITY DEFINER;

GRANT EXECUTE ON FUNCTION verify_api_key(TEXT, TEXT) TO sage_app;

-- Tenant context setter
CREATE OR REPLACE FUNCTION set_tenant_context(p_profile_id TEXT)
RETURNS VOID AS $$
BEGIN
    PERFORM set_config('app.current_profile', p_profile_id, FALSE);
END;
$$ LANGUAGE plpgsql;
```

---

## 4. Roles and Privileges

```sql
-- Schema owner: owns all tables, runs migrations
CREATE ROLE sage_schema_owner WITH LOGIN PASSWORD '...';
GRANT CREATE ON DATABASE sage_memory TO sage_schema_owner;
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO sage_schema_owner;
GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public TO sage_schema_owner;

-- Application role: NO table ownership, NO BYPASSRLS, NO SELECT on profiles
CREATE ROLE sage_app WITH LOGIN PASSWORD '...'
    NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS NOSUPERUSER;

-- Application permissions
GRANT CONNECT ON DATABASE sage_memory TO sage_app;
GRANT USAGE ON SCHEMA public TO sage_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON nodes TO sage_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON edges TO sage_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON facts TO sage_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON fact_embeddings_384 TO sage_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON conversations TO sage_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON messages TO sage_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON feedback TO sage_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO sage_app;

-- CRITICAL: REVOKE direct SELECT on profiles
REVOKE SELECT ON profiles FROM sage_app;
```

---

## 5. MCP HTTP Server (FastAPI)

### 5.1 Dependencies (Trimmed)

```
fastapi>=0.110.0
uvicorn[standard]>=0.29.0
asyncpg>=0.29.0
bcrypt>=4.1.0
python-dotenv>=1.0.0
```

*ponytail: Alembic, slowapi, and pgvector-python removed.*

### 5.2 Configuration

| Variable | Default | Description |
|:---|:---|:---|
| `SAGE_DSN` | `postgresql://sage_app:***@localhost/sage_memory` | PostgreSQL connection |
| `SAGE_API_KEY` | `change-me` | Bearer token (bcrypt hashed in DB) |
| `SAGE_RATE_LIMIT_RPM` | `100` | Requests per minute per profile |

### 5.3 Endpoints

| Method | Path | Auth | Description |
|:---|:---|:---|:---|
| GET | `/health` | No | Liveness probe (uncached) |
| POST | `/api/v1/memory/search` | Bearer | Vector + keyword hybrid search |
| POST | `/api/v1/memory/store` | Bearer | Store fact/node/edge |
| POST | `/api/v1/memory/retrieve` | Bearer | Get by ID or nearest vector |
| GET | `/api/v1/memory/context` | Bearer | Conversation context |
| POST | `/api/v1/memory/feedback` | Bearer | Submit retrieval miss |

### 5.4 Rate Limiting

In-memory dict + `asyncio.Lock()` — no Redis dependency. Per-profile, per-minute sliding window.

```python
_rate_windows: dict[str, list[float]] = {}
_rate_lock = asyncio.Lock()
```

### 5.5 Connection Pool

```python
await asyncpg.create_pool(
    dsn=SAGE_DSN,
    min_size=1,
    max_size=20,
    command_timeout=30,
    init=_init_connection,
)
```

Each checkout: `SET LOCAL app.current_profile = $profile_id` for RLS enforcement.

---

## 6. TLS and Network Security

- **nginx terminates TLS** on `0.0.0.0:8743` (handles cert hot-reload via SIGHUP)
- **Uvicorn runs plain HTTP** on `127.0.0.1:8744`
- CA-issued certificates (not self-signed), internal CA via step-ca/cfssl

---

## 7. Audit Logging

```ini
# postgresql.conf
shared_preload_libraries = 'pgaudit'
pgaudit.log = 'write, ddl'
log_destination = 'syslog'
syslog_facility = 'LOCAL0'
```

rsyslog filter: `local0.* @@siem-collector.internal:514`

**CRITICAL:** `log_destination` must be `'syslog'`, not `'stderr'`, or audit logs never leave the server.

---

## 8. Backup and PITR

- **pgBackRest** full backup weekly, incremental daily
- **WAL archiving** to S3-compatible object storage
- **PITR recovery window:** 7 days
- `archive_command` via pgBackRest `archive-push`

---

## 9. Migration from SQLite

### Phase 7 (Read-Only Cutover)
1. Set SAGE SQLite to read-only
2. Run migration script (single-pass, no resume)
3. Verify row counts + checksums match
4. Update Hermes config to point to PostgreSQL
5. `ALTER DATABASE sage_memory SET default_transaction_read_only = 'off';`

**Estimated downtime:** 5 minutes.

---

## 10. Validation Gates (Pre-Deployment)

1. RLS isolation test (tenant A cannot see tenant B)
2. API-key flow test (valid key → 200, invalid → 401)
3. PITR restore test (restore to timestamp, verify data)
4. Connection stress test (50 concurrent, no pool exhaustion)
5. pgAudit end-to-end test (DDL → syslog → SIEM)
6. Migration dry-run (row counts match, checksums pass)
7. HNSW performance test (100k facts, <50ms top-5)
8. Health/readiness endpoint test (liveness + readiness)
9. TLS certificate validation (hostname match, expiry >30 days)

---

## 11. Hardware Requirements

| Component | Spec |
|:---|:---|
| Primary DB | Dell R740, PERC 740p 8GB cache, NVMe SSD |
| PostgreSQL | 16 + pgvector + pgAudit |
| Max connections | 64 (50 app + 10 maintenance + 4 superuser) |
| Network | Gigabit LAN (R740 ↔ Ryzen) |
| Estimated latency | +5–20 ms per query, +50–200 ms per agent turn |

---

## 12. Appendix: Council Review History

| Round | Models | Status |
|:---|:---|:---|
| Round 1 | kimi-k2.6, deepseek-v4-flash, glm-5.1 | v0.1 → v0.2 (12 issues) |
| Round 2 | kimi-k2.6, deepseek-v4-flash, glm-5.1 | v0.2 → v0.3 (8 showstoppers) |
| Round 3 | kimi-k2.6, deepseek-v4-flash, glm-5.1 | v0.3 → v0.4 (3 showstoppers) |
| Round 4 | kimi-k2.7-code, glm-5.2, qwen3-coder:480b | PRD v1.0 → v1.2 |
| Ponytail + Thermonuclear | N/A (skills review) | T2.1, T2.4 identified |
| Validation Council | kimi-k2.7-code, glm-5.2, qwen3-coder:480b | PRD v1.3 approved |

---

## License

MIT
