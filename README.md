# SAGE v2.0 — PostgreSQL Memory System

SAGE (Semantic Agent Graph Engine) v2.0 is a PostgreSQL-backed memory system for AI agents. It replaces v1.0's SQLite + NumPy brute-force vector search with PostgreSQL 16 + pgvector HNSW indexes + Row-Level Security (RLS).

## Architecture

```
Hermes Agent → nginx (TLS 1.3, :8743) → FastAPI (:8744) → PostgreSQL 16 + pgvector
```

### Design Principles

1. **Security by default:** RLS enforced on every table. No tenant can read another's data.
2. **Minimal dependencies:** Seven server packages including `pgvector` asyncpg codec for vector I/O.
3. **Offline embeddings:** Sentence-transformers runs in the ingest worker, not the server.
4. **Resumable migration:** Batched checkpointing with advisory locks.
5. **Immutable audit:** pgAudit → rsyslog → SIEM. No in-DB audit log.

## Quick Start

### 1. PostgreSQL Setup

```bash
sudo apt install postgresql-16 postgresql-16-pgaudit postgresql-16-pgvector
sudo sed -i "s/#shared_preload_libraries = ''/shared_preload_libraries = 'pgaudit'/" /etc/postgresql/16/main/postgresql.conf
sudo systemctl restart postgresql

# Deploy schema (in order — critical)
cd schema/
psql -d sage -f 00_extensions.sql   # Roles FIRST
psql -d sage -f 01_profiles.sql
psql -d sage -f 02_graph.sql
psql -d sage -f 03_semantic.sql
psql -d sage -f 04_episodic.sql
psql -d sage -f 05_feedback.sql
psql -d sage -f 06_migration_state.sql
psql -d sage -f 07_roles.sql

# Restart PostgreSQL, then run pgAudit setup
sudo systemctl restart postgresql
psql -d sage -f 02_pgaudit.sql
```

### 2. Server Setup

```bash
cd src/
pip install -r requirements-server.txt

# Create first profile (generates API key)
python3 -c "
import uuid, argon2
ph = argon2.PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4)
key = str(uuid.uuid4()).replace('-', '')
print(f'API Key: {key}')
print(f'Prefix: {key[:8]}')
print(f'Hash: {ph.hash(key)}')
"

# Insert into PostgreSQL, then run
uvicorn sage_mcp_server:app --host 127.0.0.1 --port 8744
```

### 3. Migrate from v1.0

```bash
# Dry run first (requires profile UUID)
python3 src/sage_migrate.py --dry-run --sage-dir ~/.hermes/sage --profile <uuid>

# Execute
python3 src/sage_migrate.py --sage-dir ~/.hermes/sage --profile <uuid>
```

### 4. Ingest Hermes Memories

```bash
python3 src/hermes_ingest.py \
  --db ~/.hermes/state.db \
  --memories ~/.hermes/memory/user.md \
  --profile <profile_id>
```

## File Structure

| Path | Purpose |
|:---|:---|
| `schema/` | PostgreSQL DDL — deploy in numeric order |
| `src/sage_mcp_server.py` | FastAPI MCP server (13 endpoints) |
| `src/sage_migrate.py` | SQLite → PostgreSQL migration |
| `src/hermes_ingest.py` | Hermes memory ingestion |
| `config/` | nginx + systemd configs |
| `tests/` | 10 validation gates |
| `docs/` | Zero-assumption technical docs |
| `reviews/` | Council + adversarial review history |

## Documentation

- **ROADMAP.md** — Complete handoff guide with phases, runbooks, security checklist
- **docs/TECHNICAL_SPECIFICATION.md** — Zero-assumption technical reference
- **docs/MIGRATION.md** — v1.0 → v2.0 migration guide

## Security

- **Tenant isolation:** RLS + FORCE ROW LEVEL SECURITY on all tables
- **API keys:** Argon2id-hashed, prefix-indexed, verified via SECURITY DEFINER function
- **No direct profiles access:** `sage_app` role has `NO SELECT` on profiles table
- **Audit:** pgAudit → rsyslog → external SIEM (no in-DB audit log)
- **TLS:** TLS 1.3 only, HSTS header, nginx reverse proxy

## Council Review

This codebase has been through **15 rounds of LLM Council review** (PRD + code):
- PRD v2.0 → v2.7: Approved after 9 rounds
- Code review: 5 rounds, unanimous approval from all 3 members
- Adversarial review: Ponytail + Pocock + Karpathy + Thermonuclear

See `reviews/` for detailed findings and fix history.

## License

MIT
