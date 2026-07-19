# SAGE v2.0 — PostgreSQL Memory System

SAGE (Semantic Agent Graph Engine) v2.0 is a **centralized PostgreSQL memory service** for AI agents. Multiple agent instances (Hermes on different VMs, batch jobs, tools) connect over HTTPS to one server and share semantic memory, episodic history, and a knowledge graph — with tenant isolation via Row-Level Security (RLS).

**Install:** the complete, verified server + client runbook is **`docs/INSTALL.md`**; production hardening detail in **`docs/DEPLOYMENT.md`**. Prefer a dedicated Linux server for production.

---

## Use Case: Multi-Agent Shared Memory

```
┌──────────────────┐     ┌──────────────────┐     ┌──────────────────┐
│  hermes-main VM  │     │  agent VM #2     │     │  agent VM #3     │
│  (local LLMs)    │     │  (cloud LLMs)    │     │  (tools/cron)    │
└────────┬─────────┘     └────────┬─────────┘     └────────┬─────────┘
         │    HTTPS :8743 (TLS)   │                        │
         └────────────────────────┼────────────────────────┘
                                  ▼
                    ┌─────────────────────────┐
                    │  sage-server VM         │
                    │  nginx → FastAPI → PG16 │
                    │  + pgvector HNSW        │
                    └─────────────────────────┘
```

Agents that should **share memory** use the **same API key** (one profile). Tag writes with `source` / `metadata.agent_id` to track origin.

**Sensitive / customer data:** Use separate profiles and `SAGE_PII_POLICY=reject` for cloud/remote agents. See **`docs/DATA_GOVERNANCE.md`** — local inference for sensitive work should not share a profile with cloud LLM agents.

---

## Architecture

```
Agent VMs → nginx (TLS 1.3, :8743) → FastAPI (:8744, loopback) → PostgreSQL 16 + pgvector
```

### Design Principles

1. **Security by default:** RLS on every table; profile derived from API key, never from request body.
2. **Minimal server deps:** Seven Python packages; embeddings computed on agents.
3. **Resumable migration:** Batched checkpoints from v1 SQLite.
4. **Audit:** pgAudit → rsyslog → SIEM (no in-DB audit log).

---

## Documentation

| Document | Purpose |
|:---|:---|
| **[docs/INSTALL.md](docs/INSTALL.md)** | **Full install runbook** — server + Hermes clients, verified end-to-end |
| **[client/hermes/README.md](client/hermes/README.md)** | Hermes connector install (Linux/macOS/Windows) |
| **[ROADMAP.md](ROADMAP.md)** | Phases to finish production deployment |
| **[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)** | Server install hardening detail (PostgreSQL, API, TLS) |
| **[docs/DATA_GOVERNANCE.md](docs/DATA_GOVERNANCE.md)** | PII control, profile tiers, local vs cloud agents |
| **[docs/TECHNICAL_SPECIFICATION.md](docs/TECHNICAL_SPECIFICATION.md)** | API, schema, security |
| **[docs/MIGRATION.md](docs/MIGRATION.md)** | v1 SQLite → v2 PostgreSQL |
| **[docs/napmem/PRD.md](docs/napmem/PRD.md)** | NapMem memory pyramid restructure — PRD and phase specs |
| **[docs/napmem/RUNBOOK.md](docs/napmem/RUNBOOK.md)** | NapMem production rollout checklist |
| **[docs/napmem/JUNIOR_DEV_FULL_GUIDE.md](docs/napmem/JUNIOR_DEV_FULL_GUIDE.md)** | **NapMem fix handoff** — full guide for implementers |
| **[docs/napmem/JUNIOR_DEV_TASKS.md](docs/napmem/JUNIOR_DEV_TASKS.md)** | NapMem fix task checklist |
| **[docs/napmem/ADVERSARIAL_REVIEW.md](docs/napmem/ADVERSARIAL_REVIEW.md)** | Latest NapMem code/doc audit |

---

## Server Quick Start (summary)

Full steps in **`docs/DEPLOYMENT.md`**.

```bash
# On sage-server VM
sudo apt install postgresql-16 postgresql-16-pgvector postgresql-16-pgaudit nginx
bash schema/deploy_schema.sh "postgresql://postgres@localhost/sage"
pip install -r src/requirements-server.txt
# Configure .env, systemd, nginx TLS
python3 tests/run_all_gates.py --require-live   # must PASS before production (no skips)
```

---

## API Overview

13 REST endpoints under `/api/v1/` — search, store, conversations, feedback. Auth:

```
Authorization: Bearer <api_key>
```

API key prefix: first **16** characters. Generate and insert profile per **`docs/DEPLOYMENT.md` §5**.

---

## File Structure

| Path | Purpose |
|:---|:---|
| `schema/` | PostgreSQL DDL — deploy in numeric order |
| `src/sage_mcp_server.py` | FastAPI server |
| `src/sage_migrate.py` | v1 SQLite migration |
| `src/hermes_ingest.py` | Hermes state.db ingestion |
| `config/` | nginx + systemd |
| `tests/` | Validation gates `gate_00`–`gate_09` |

---

## Status

- **Code:** Phase 0–5 audit fixes merged; core v2.0 complete
- **Production:** Not ready until gates pass on deployment server
- **Target hardware:** Linux server VM (e.g. Xeon 6500 dual-CPU, 10GbE); Hermes on sibling VM

---

## License

MIT
