# SAGE v2.0 — Operations, Maintenance & Enhancements

Guide for running SAGE as a **shared memory hub** for multiple AI agents on a dedicated server (Xeon 6500 / 10GbE deployment).

---

## Daily / Automated Checks

Run these from **sage-server** via cron or systemd timers.

### 1. Liveness and readiness

```bash
#!/bin/bash
# /opt/sage-mcp/scripts/check_health.sh
set -euo pipefail
curl -sf --max-time 5 http://127.0.0.1:8744/health >/dev/null
curl -sf --max-time 5 http://127.0.0.1:8744/ready >/dev/null
```

Schedule every 1–5 minutes. Alert on failure (email, webhook, or monitoring stack).

### 2. TLS certificate expiry

Gate 09 logic or:

```bash
echo | openssl s_client -connect sage.internal:8743 2>/dev/null \
  | openssl x509 -noout -checkend $((30*86400)) \
  || echo "ALERT: cert expires within 30 days"
```

### 3. Disk space

```bash
df -h /var/lib/postgresql | awk 'NR==2 {gsub(/%/,"",$5); if ($5+0 > 85) print "ALERT: disk "$5"%"}'
```

### 4. PostgreSQL connectivity

```bash
psql "$SAGE_DSN" -c "SELECT 1" >/dev/null
```

### 5. Connection count

```sql
SELECT count(*) AS connections,
       count(*) FILTER (WHERE state = 'active') AS active
FROM pg_stat_activity
WHERE datname = 'sage';
```

Alert if `connections` approaches `max_connections` (default 100). **Add PgBouncer** before raising `max_connections` blindly.

---

## Weekly Maintenance

| Task | Command / action |
|:---|:---|
| Vacuum analyze | `sudo -u postgres vacuumdb -d sage --analyze-in-stages` |
| Index bloat check | Query `pg_stat_user_indexes` for idx_scan vs seq_scan on `facts` |
| Slow queries | Enable `pg_stat_statements`, review top 10 by mean time |
| Backup verify | Restore latest dump to staging DB, run Gate 01 |
| Gate smoke test | Restart `sage-mcp` after any `src/` pull, then `.venv/bin/python tests/run_all_gates.py` |
| Review logs | `journalctl -u sage-mcp --since "7 days ago"` for 5xx patterns |

### HNSW index maintenance

After large imports (>10k facts):

```sql
REINDEX INDEX CONCURRENTLY idx_fact_embeddings_384_hnsw;  -- if supported
VACUUM ANALYZE fact_embeddings_384;
```

Monitor query latency via Gate 07 with `SAGE_HNSW_FULL=1` on staging.

---

## Backup Strategy

### Nightly logical backup

```bash
#!/bin/bash
# /opt/sage-mcp/scripts/backup.sh
STAMP=$(date +%Y%m%d)
pg_dump -h localhost -U sage_schema_owner -d sage \
  | gzip > /var/backups/sage/sage_${STAMP}.sql.gz
find /var/backups/sage -name '*.sql.gz' -mtime +14 -delete
```

### PITR (recommended for production)

Configure in `postgresql.conf`:

```ini
archive_mode = on
archive_command = 'cp %p /var/backups/sage/wal/%f'
```

Test restore quarterly.

---

## Multi-Agent Operations

### Shared memory pattern

| Agents | Profiles | API keys |
|:---|:---|:---|
| Fleet that should collaborate | 1 shared profile | 1 key (or key per VM with same profile — requires schema change; use 1 key today) |
| Staging vs production | 2 profiles | 2 keys |
| Untrusted third-party agent | Separate profile | Separate key + firewall rule |

### Agent attribution (use now)

Every store call should include:

```json
{
  "source": "hermes-main",
  "metadata": {
    "agent_id": "hermes-main",
    "hostname": "hermes-main",
    "model": "qwen3-32b"
  }
}
```

Enables debugging (“who wrote this?”) without schema changes.

### Detecting stale agents

**Not built-in today.** Recommended addition: heartbeat table or `profiles.metadata.last_seen` updated on each authenticated request (see Enhancements).

### Conflict / duplicate facts

Facts dedupe on `(profile_id, text_hash)`. Two agents storing identical text → one row. Near-duplicates remain separate — consider a future merge job.

---

## Monitoring Recommendations

### Minimum (no new code)

- Cron health check + disk + cert
- pgAudit → rsyslog → central log host
- nginx access log aggregation
- **Recall drift check** (see below) — the one memory-specific signal

### Recall telemetry (R7-C2)

Every retrieval emits one flat line. This is the only signal that distinguishes "the agent is
answering badly" from "the agent is answering badly *because retrieval degraded*".

```
2026-08-02 11:04:17 INFO [a1b2c3] recall endpoint=context hybrid=1 returned=5 usable=4 top=0.7912 median=0.5140 empty=0
```

| Field | Meaning |
|:---|:---|
| `endpoint` | `search` or `context` — **never pool these**, they have different callers |
| `hybrid` | `1` when the FTS arm ran; the arms have different score distributions |
| `returned` | hits handed to the caller |
| `usable` | hits at/above `SAGE_RECALL_FLOOR`, plus all keyword-only hits |
| `top` / `median` | best and median score over *scored* hits; `na` if none carried a score |
| `empty` | `1` when nothing usable came back |

**Empty results log at WARNING, everything else at INFO.** Watch WARNING alone and you catch
every turn where the agent had no memory.

Aggregate the trend:

```bash
journalctl -u sage --since "24 hours ago" | python scripts/report_recall.py

# group             queries   empty  usable     p50     p90
# ------------------------------------------------------------
# context/hybrid         42    7.1%    3.40   0.612   0.804
# search/vector           6    0.0%    4.00   0.559   0.702
```

`empty` is the headline. A **rising** `empty` or **falling** `p50` over days is the drift
signature — a degrading HNSW index, a client sending unnormalized embeddings, or a corpus that
outgrew `top_k`. A single high reading is usually negative queries doing their job.

Alerting from cron:

```bash
journalctl -u sage --since "1 hour ago" \
  | python scripts/report_recall.py --fail-over-empty-rate 0.25 \
  || echo "SAGE recall degraded" | mail -s "SAGE alert" ops@example.com
```

**Ceiling:** this is log-derived, so history equals log retention. If you need longer, promote
the emitter to a `retrieval_metrics` table with a policy in `schema/08_retention.sql` — the
emitter is one function and the parser is already separate.

`SAGE_RECALL_FLOOR` (default `0.30`) mirrors `PREFETCH_SIMILARITY_FLOOR` in the Hermes client.
It is observational only — raising it changes what is *counted* as usable, never what is
returned. **If you change the client floor, change this to match**, or the telemetry describes a
system you are not running.

### Memory inspector (R7-C3)

`GET /api/v1/inspect` renders the profile doc, topic tracks, record counts, recent facts, the
supersede chain and the consolidation checkpoint as one read-only HTML page. It is the fastest
path through the "it forgot something" runbook below.

Browsers cannot set an `Authorization` header by typing a URL, and a `?key=` parameter would put
the API key in browser history, referrers and access logs. Either fetch it:

```bash
curl -sS -H "Authorization: Bearer $SAGE_API_KEY" \
    http://127.0.0.1:8744/api/v1/inspect > /tmp/sage.html && xdg-open /tmp/sage.html
```

…or have nginx inject the header on a localhost-only location:

```nginx
location /api/v1/inspect {
    allow 127.0.0.1;
    deny  all;
    proxy_set_header Authorization "Bearer <operator key>";
    proxy_pass http://127.0.0.1:8744;
}
```

The page is served with `Content-Security-Policy: default-src 'none'` and contains no
JavaScript. Everything it shows is stored, untrusted text — displayed, never executed.

### Auth-failure rate limit and `X-Forwarded-For` (R9)

Failed-auth throttling keys off client IP via `_client_ip()`. When the TCP peer is listed in
`SAGE_TRUSTED_PROXY_IPS` (default `127.0.0.1,::1`), SAGE reads the **rightmost** hop from
`X-Forwarded-For` / `X-Real-IP` — the address nginx appended with `$proxy_add_x_forwarded_for`
(the peer nginx actually saw). Leftmost hops are client-supplied and must not be trusted when
nginx appends rather than replaces.

Canonical config: `config/sage_nginx.conf` (`proxy_set_header X-Real-IP $remote_addr`).

### Recommended additions (software changes)

| Addition | Benefit |
|:---|:---|
| **`GET /metrics` Prometheus** | Request rate, latency histogram, pool size, 401 count |
| **`pg_stat_statements`** | Find slow vector queries |
| **Structured JSON logging** | Parseable request_id (already in server) → Loki/ELK |
| **Synthetic probe from agent subnet** | Detect firewall regressions |

Example Prometheus metrics to expose:

```
sage_http_requests_total{endpoint,status}
sage_db_pool_available
sage_db_pool_size
sage_search_duration_seconds_bucket
sage_auth_failures_total
```

---

## Suggested Software Enhancements

Prioritized for your multi-agent / shared-memory use case.

### P0 — Do before scaling agents

1. **Data governance** — `docs/DATA_GOVERNANCE.md`: separate profiles for cloud vs local sensitive agents; `SAGE_PII_POLICY=reject` on shared tier
2. **Agent heartbeat / registry**
   - Table `agent_sessions (profile_id, agent_id, last_seen, metadata)`
   - Update on authenticated request
   - Ops dashboard: which agents are alive

2. **Backup restore gate**
   - Automate Gate 03 PITR / restore script in CI or weekly cron

3. **Search filter by `source` / `agent_id`**
   - API: `"filter": {"source": "hermes-main"}` on `/memory/search`
   - Reduces cross-agent noise in retrieval

### P1 — Quality of life

4. **Fact dedup / merge tool**
   - Batch job: cluster similar embeddings, suggest merges
   - CLI: `sage_dedup.py --profile <uuid> --threshold 0.95`

5. **PgBouncer**
   - Transaction pooling in front of PostgreSQL
   - Essential if >15 agents hit API concurrently

6. **Embedding model version guard**
   - Reject or warn when `model_version` on store ≠ cluster default
   - Prevents silent search degradation when one agent upgrades model

7. **Admin CLI** (schema owner only; no new server deps)
   - `python scripts/sage_admin.py profiles list|create`
   - `python scripts/sage_admin.py profiles compromise-response --confirm-ioc` — **IoC only**
     (see [SECRET_COMPROMISE_RUNBOOK.md](SECRET_COMPROMISE_RUNBOOK.md); no scheduled rotation)

### P2 — Integration depth

8. **Graph traversal API**
   - `GET /api/v1/graph/neighbors/{node_id}`
   - Uses existing `nodes` / `edges` tables

9. **Webhook on memory write**
   - POST to configured URL on store (for agent coordination buses)

10. **Read replica routing**
    - Search → replica, writes → primary
    - Worth it when fact count >500k

11. **Memory TTL / archival**
    - `metadata.expires_at` + nightly job to soft-delete or export cold facts

### P3 — Security hardening

12. **mTLS client certificates per agent VM**
    - nginx `ssl_client_certificate` + map to profile
    - Rotate per-VM certs without sharing bearer token

13. **IP allowlist middleware**
    - Optional second layer: profile bound to CIDR in `profiles.metadata`

14. **Dual-hash rotation window**
    - Deferred: SAGE uses IoC-only single-key replacement via `sage_admin.py`; dual-hash adds
      complexity without a scheduled-rotation use case.

---

## Performance Tuning (Dual Xeon + 10GbE)

| Layer | Tuning |
|:---|:---|
| Network | Jumbo frames only if end-to-end supported; otherwise default MTU is fine |
| nginx | `keepalive 32` (already set); increase if many idle agents |
| FastAPI | **`SAGE_WORKERS=1` — higher values exit at import.** Rate limiting is per-process in-memory, so N workers would grant each profile N× its limit (R3-P3). Scale with a shared rate-limit backend first, not by raising this. |
| PostgreSQL | `shared_buffers` 25% RAM; monitor `pg_stat_bgwriter` |
| pgvector | HNSW params set at index creation — rebuild if recall drops |
| Agents | Batch stores via `/memory/batch_store` (up to 100) to reduce round trips |

**Latency budget:** agent embed (~10–50ms local) + HTTPS round trip (<1ms on 10GbE LAN) + DB search (target <50ms for 100k facts).

---

## Incident Runbook

### SAGE API down

```bash
sudo systemctl status sage-mcp nginx postgresql
sudo journalctl -u sage-mcp -n 100 --no-pager
curl -s http://127.0.0.1:8744/health
```

Restart order: PostgreSQL → sage-mcp → nginx.

### Agents get 401

- **IoC key change?** If an operator ran `sage_admin.py profiles compromise-response`, redeploy
  `SAGE_API_KEY` on every agent for that profile. See [SECRET_COMPROMISE_RUNBOOK.md](SECRET_COMPROMISE_RUNBOOK.md).
- Prefix is first **16** characters of the current key (`profiles.api_key_prefix`).
- Profile row exists? `python scripts/sage_admin.py profiles list` (requires `SAGE_SCHEMA_DSN`).

### Search returns empty

- Embeddings present? `SELECT count(*) FROM fact_embeddings_384;`
- Wrong profile? Agents must use same API key for shared memory.
- Model mismatch? All agents must use 384-dim `all-MiniLM-L6-v2` unless you migrate embeddings.
- Is it *systemic* or one query? `journalctl -u sage --since "1 hour ago" | python scripts/report_recall.py`
  — a high `empty` rate across many queries points at the index or the embedding model, a single
  empty result is usually just a negative query behaving correctly.

### "It forgot something it definitely knew"

The most common memory complaint, and it is usually **not** a retrieval failure. Work down this
list in order:

**1. Was the fact superseded?** Reconciliation never deletes; it flips `status` and points
`superseded_by` at the replacement. An LLM rewrite that dropped a qualifier looks exactly like
amnesia.

```bash
curl -sS -H "Authorization: Bearer $SAGE_API_KEY" \
    http://127.0.0.1:8744/api/v1/inspect > /tmp/sage.html   # read the Supersede chain section
```

```sql
-- or directly, if you prefer psql
SELECT f.text AS old, r.text AS replacement, f.created_at
FROM facts f JOIN facts r ON r.id = f.superseded_by
WHERE f.profile_id = :pid AND f.status = 'superseded'
ORDER BY f.created_at DESC LIMIT 20;
```

**2. Was it budgeted out of the context?** A non-empty `budget.dropped` means the agent was
handed less memory than exists.

```bash
journalctl -u sage --since "1 hour ago" | grep "context budget exceeded"
```

If this fires routinely, raise the caller's `budget_chars` or lower its `recent_messages` —
messages are the layer that yields first.

**3. Did retrieval simply miss it?** Check the recall trend (below). A falling `p50` or rising
`empty` rate over days is drift, not a one-off.

**4. Has the consolidation worker stalled?** The fact may never have been extracted. The
inspector's *Consolidation checkpoint* section shows how far behind the worker is.

### Database full

- Expand volume or run archival job.
- `VACUUM FULL` only as last resort (locks tables).

### Rollback to SQLite (Hermes)

1. Point Hermes config back to local SQLite memory
2. Restart Hermes — PostgreSQL data preserved for forensics
3. Fix forward; do not delete PG data until root cause found

---

## Validation Gate Schedule

| When | Gates |
|:---|:---|
| After schema change | 00, 01 |
| After server deploy | 03, 08, 09 |
| Weekly cron | Full `run_all_gates.py` |
| Before agent fleet expansion | 04 (stress) |
| After bulk import | 07 (HNSW) |

---

## Related Docs

- **ROADMAP.md** — completion phases
- **DEPLOYMENT.md** — install steps
- **TECHNICAL_SPECIFICATION.md** — API reference
- **MIGRATION.md** — v1 cutover
