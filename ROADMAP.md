# SAGE v2.0 — Production Completion Roadmap

**Date:** 2026-06-27  
**Repo:** github.com/3s10/sage-postgres  
**Target:** Dedicated Linux server (Xeon 6500 dual-CPU, 10GbE) — **not** a developer workstation

---

## Purpose

SAGE v2.0 is a **centralized memory service** for AI agents. Multiple Hermes (or other) agent instances running on **different VMs or physical machines** connect over your LAN to one PostgreSQL-backed store so they share:

- Semantic facts and vector search (pgvector HNSW)
- Episodic conversation history
- Knowledge graph nodes/edges
- Agent feedback on memory quality

Each **profile** is an isolation boundary (tenant). Agents that should share memory use the **same profile / API key**. Agents that must stay isolated get separate profiles.

---

## Current Status

| Area | Status |
|:---|:---|
| Schema DDL, RLS, roles | Done — deploy with `schema/deploy_schema.sh` |
| FastAPI MCP server (13 endpoints) | Done — needs server install + systemd |
| Migration + Hermes ingest scripts | Done — run on server or jump host with v1 data |
| Validation gates (`gate_00`–`gate_09`) | Done — **must pass on production host** |
| Server deployment docs | This roadmap + `docs/DEPLOYMENT.md` |
| Multi-agent ops playbook | `docs/OPERATIONS.md` |
| Recommended future features | Section below + `docs/OPERATIONS.md` |

**Verdict:** Code-complete for v2.0 core. **Not production-ready** until gates pass on the deployment server and Hermes agents are pointed at the live endpoint.

---

## Deployment Topology (Your Hardware)

Recommended layout on the Xeon 6500 host with 10GbE:

```
┌─────────────────────────────────────────────────────────────────────────┐
│  Xeon 6500 dual-CPU host (10GbE)                                        │
│                                                                         │
│  ┌─────────────────────────────┐   ┌─────────────────────────────┐     │
│  │  VM: sage-server            │   │  VM: hermes-main            │     │
│  │  ─────────────────          │   │  ───────────────            │     │
│  │  PostgreSQL 16 + pgvector   │   │  Hermes agent (primary)     │     │
│  │  FastAPI (:8744 loopback)   │◄──│  connects via TLS :8743     │     │
│  │  nginx TLS (:8743)          │   │  embedding client-side      │     │
│  │  pgAudit → rsyslog          │   └─────────────────────────────┘     │
│  └──────────────▲──────────────┘                                        │
│                 │ 10GbE / private VLAN                                   │
│  ┌──────────────┴──────────────┐   ┌─────────────────────────────┐     │
│  │  Other agent VMs / machines │   │  Optional: PgBouncer        │     │
│  │  (Hermes, tools, batch jobs)│   │  if >20 concurrent agents   │     │
│  └─────────────────────────────┘   └─────────────────────────────┘     │
└─────────────────────────────────────────────────────────────────────────┘
```

**Rules:**

1. **PostgreSQL listens only on the sage-server VM** (private IP). Never expose port 5432 to the LAN or internet.
2. **Agents talk only to nginx** on `https://<sage-server>:8743`.
3. **Embeddings are computed on the agent** (or ingest worker), not on the SAGE server — the API accepts pre-computed 384-dim vectors.
4. **One shared profile** for agents that should see the same memory; tag writes with `source` / `metadata.agent_id` for attribution.

Full install steps: **`docs/DEPLOYMENT.md`**.

---

## Completion Phases

### Phase 1 — Server VM provisioning (Day 1)

- [ ] Create `sage-server` VM (Ubuntu 24.04 LTS recommended)
  - **RAM:** 32 GB minimum for PostgreSQL + HNSW (64 GB preferred on dual-Xeon)
  - **Disk:** NVMe, 100 GB+ for DB + WAL; separate volume for backups
  - **vCPU:** 8+ cores (PostgreSQL benefits from parallel query / maintenance)
- [ ] Create `hermes-main` VM on same host (separate from sage-server)
- [ ] Configure private network / VLAN between VMs (10GbE bridge)
- [ ] Set static IP for sage-server (e.g. `10.0.10.10`)
- [ ] Firewall on sage-server: allow **8743/tcp** from agent subnet only; deny 5432 inbound from LAN
- [ ] NTP/chrony synced on all VMs
- [ ] Create `sage` system user for the API service

**Exit criteria:** Agent VM can `ping` sage-server; port 5432 not reachable from agent VM.

---

### Phase 2 — PostgreSQL + schema (Day 1–2)

- [ ] Install PostgreSQL 16, pgvector, pgAudit (see `docs/DEPLOYMENT.md`)
- [ ] Tune `postgresql.conf` for server RAM (shared_buffers, work_mem, maintenance_work_mem)
- [ ] Enable pgAudit (`shared_preload_libraries`), restart, run `schema/02_pgaudit.sql`
- [ ] Create database `sage`
- [ ] Set login passwords for `sage_app`, `sage_migrator`, `sage_schema_owner`
- [ ] Deploy schema: `bash schema/deploy_schema.sh "postgresql://postgres@localhost/sage"`
- [ ] Run **Gate 00** and **Gate 01** — must PASS (not skip)

**Exit criteria:** `verify_schema.sql` all checks OK; Gate 01 PASS.

---

### Phase 3 — SAGE API + TLS (Day 2)

- [ ] Install Python 3.12+, venv at `/opt/sage-mcp`
- [ ] `pip install -r src/requirements-server.txt`
- [ ] Copy `.env.example` → `/opt/sage-mcp/.env`, set `SAGE_DSN`
- [ ] Issue TLS cert (internal CA or mkcert for lab; step-ca for prod)
- [ ] Install `config/sage_nginx.conf`, set `server_name` to sage-server FQDN/IP
- [ ] Install `config/sage-mcp.service`, enable systemd
- [ ] Create first **shared memory profile** + API key (see `docs/DEPLOYMENT.md`)
- [ ] Run **Gate 03**, **Gate 08**, **Gate 09** — must PASS

**Exit criteria:** `curl -k https://<sage-server>:8743/health` returns 200 from agent VM.

---

### Phase 4 — Agent integration (Day 2–3)

- [ ] Create **general-shared** profile for remote Ollama + cloud agents (`pii_policy: reject` in metadata)
- [ ] Keep local sensitive agents on **separate profile** or local SQLite — see `docs/DATA_GOVERNANCE.md`
- [ ] Set `SAGE_PII_POLICY=reject` in `/opt/sage-mcp/.env`
- [ ] Disable episodic sync to SAGE for cloud agents (semantic facts only, sanitized)
- [ ] Verify agent can search/store (manual curl or Hermes session)
- [ ] Run **Gate 02** (RLS — create second profile to confirm isolation)
- [ ] Run **Gate 04** (connection stress — simulates multi-agent load)

**Exit criteria:** Two agent VMs read the same fact after one agent stores it.

---

### Phase 5 — Validation gates (Day 3)

Run on **sage-server** (with venv + deps):

```bash
cd /opt/sage-mcp
python3 -m venv .venv
.venv/bin/pip install -r src/requirements-server.txt -r src/requirements-migrate.txt requests
export SAGE_DSN="postgresql://sage_app:***@localhost/sage"
export SAGE_BASE_URL="https://127.0.0.1:8743"
export SAGE_API_KEY="<your-key>"
.venv/bin/python tests/run_all_gates.py
```

| Gate | Must pass? | Notes |
|:---|:---:|:---|
| 00 DDL deploy | Yes | Re-run after any schema change |
| 01 Schema | Yes | |
| 02 RLS isolation | Yes | |
| 03 API key | Yes | Set `SAGE_API_KEY` |
| 04 Connection stress | Yes | Proxy for multi-agent concurrency |
| 05 pgAudit | Yes | Confirm rsyslog receives audit lines |
| 06 Migration dry-run | If v1 data | Copy `~/.hermes/sage` to server first |
| 07 HNSW perf | Yes | Tune target with `SAGE_HNSW_TARGET_MS` |
| 08 Health probe | Yes | |
| 09 TLS | Yes | |

**Exit criteria:** `run_all_gates.py` exit 0 with zero FAIL lines.

---

### Phase 6 — Data migration (optional, Day 3–4)

Only if moving from SAGE v1 SQLite:

- [ ] Copy `~/.hermes/sage/` from source machine to sage-server
- [ ] `chmod 444` SQLite files (read-only safety)
- [ ] Dry run: `sage_migrate.py --dry-run --sage-dir ... --profile <uuid>`
- [ ] Live migration with `SAGE_MIGRATE_DSN` (migrator role)
- [ ] Hermes ingest: `hermes_ingest.py --db state.db --memories ...`
- [ ] Verify row counts + embedding counts

See **`docs/MIGRATION.md`**.

---

### Phase 7 — Production hardening (Day 4–5)

- [ ] **Backups:** daily `pg_dump` + WAL archiving for PITR (Gate 03 PITR script when added)
- [ ] **Monitoring:** cron or systemd timer for health + disk + cert expiry (see `docs/OPERATIONS.md`)
- [ ] **Log rotation:** journald + nginx access logs
- [ ] **Secrets:** API keys in agent VM secrets store, not plain config in git
- [ ] **Rate limits:** tune nginx `limit_req` for expected agent count
- [ ] **Documentation:** record sage-server IP, profile UUIDs, on-call runbook

**Exit criteria:** Backup restore tested once; monitoring alerts on `/health` failure.

---

### Phase 8 — Recommended enhancements (post-v2.0)

Prioritized additions for multi-agent shared memory at scale. Details in **`docs/OPERATIONS.md`**.

| Priority | Item | Why |
|:---|:---|:---|
| P0 | **Data governance** — profile tiers + `SAGE_PII_POLICY=reject` | Block customer PII on shared tier |
| P0 | Agent attribution convention (`metadata.agent_id`) | Know which agent wrote what |
| P0 | Scheduled backup + restore drill | Dual-Xeon box is single point of failure for shared memory |
| P1 | `/metrics` Prometheus endpoint | Pool saturation, query latency, error rates |
| P1 | PgBouncer in transaction mode | Many agents × connection pool overhead |
| P1 | PostgreSQL `pg_stat_statements` + weekly review | Find slow vector queries |
| P2 | Fact dedup on `text_hash` at ingest | Agents re-storing same memory |
| P2 | Memory TTL / archival job | Prevent unbounded growth |
| P2 | mTLS per agent VM | Stronger than shared bearer token on LAN |
| P3 | Read replica for search | If write load stays on primary |
| P3 | Graph traversal API | Use existing `nodes`/`edges` from agents |

---

## Multi-Agent Memory Model

SAGE does **not** yet have a first-class “agent registry.” Use this pattern today:

| Goal | Approach |
|:---|:---|
| Agents share non-sensitive memory | One `general-shared` profile, one API key, `SAGE_PII_POLICY=reject` |
| Local sensitive / customer work | **Separate profile** or local SQLite only — never same key as cloud agents |
| Agents isolated | Separate profiles, separate API keys |
| Attribute writes | Set `source` and `metadata.agent_id` on store calls |
| Block PII/customer data | Server `SAGE_PII_POLICY=reject` + agent sanitization — see **`docs/DATA_GOVERNANCE.md`** |

---

## Hardware Notes (Xeon 6500 + 10GbE)

- **Bottleneck is usually RAM and index size**, not network — vector payloads are small; latency matters more than bandwidth on 10GbE.
- Allocate **≥25% of VM RAM** to PostgreSQL `shared_buffers` (cap ~8 GB unless you have 64+ GB total).
- Keep PostgreSQL and FastAPI on the **same VM** to avoid network hop for every query; agents stay remote.
- If the dual-CPU host runs many VMs, **pin vCPUs** for sage-server to reduce noisy-neighbor latency on HNSW queries.

---

## Security Checklist (Production)

- [ ] `sage_app` has NOBYPASSRLS
- [ ] `sage_app` cannot SELECT `profiles` directly (only `verify_api_key`)
- [ ] All tables FORCE ROW LEVEL SECURITY
- [ ] PostgreSQL not exposed on LAN
- [ ] TLS 1.3 only on nginx; cert expiry monitored
- [ ] pgAudit → rsyslog (not in-DB audit table)
- [ ] API keys rotated on compromise; per-environment keys (staging vs prod)

---

## Document Index

| Document | Purpose |
|:---|:---|
| **ROADMAP.md** (this file) | Completion phases and decisions |
| **docs/DEPLOYMENT.md** | Step-by-step server install |
| **docs/DATA_GOVERNANCE.md** | PII / sensitive data control (local vs cloud agents) |
| **docs/OPERATIONS.md** | Maintenance, monitoring, feature recommendations |
| **docs/TECHNICAL_SPECIFICATION.md** | API, schema, security reference |
| **docs/MIGRATION.md** | v1 → v2 data migration |
| **README.md** | Project overview |

---

## Council / Review History

- PRD v2.7: Council approved (15 rounds)
- Adversarial audit v3.0: REJECT → Phase 0–5 fixes applied
- **Next review trigger:** All gates PASS on production server
