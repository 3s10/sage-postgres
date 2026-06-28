# Deploy artifacts

Infrastructure configs for **sage-server** (dedicated Linux VM). Agents connect remotely over HTTPS — nothing in this directory runs on agent VMs except copied config snippets.

---

## Files

| File | Install target | Purpose |
|:---|:---|:---|
| `../config/sage_nginx.conf` | `/etc/nginx/conf.d/sage-mcp.conf` | TLS reverse proxy (:8743) |
| `../config/sage-mcp.service` | `/etc/systemd/system/sage-mcp.service` | FastAPI systemd unit |
| `../schema/deploy_schema.sh` | Run once on server | Ordered DDL deploy |

---

## Deployment checklist

1. Read **`docs/DEPLOYMENT.md`** end-to-end
2. Follow **`ROADMAP.md`** phases 1–7
3. Run **`tests/run_all_gates.py`** on server — all gates PASS
4. Configure Hermes on agent VMs per DEPLOYMENT §8
5. Set up cron jobs from **`docs/OPERATIONS.md`**

---

## Server paths (convention)

```
/opt/sage-mcp/              Application + venv
/opt/sage-mcp/.env          Secrets (mode 600)
/var/backups/sage/          pg_dump archives
```

Adjust paths in `sage-mcp.service` if you use a different layout.

---

## pgAudit

Not automated in `deploy_schema.sh`. After PostgreSQL restart with `shared_preload_libraries = 'pgaudit'`:

```bash
psql -d sage -f schema/02_pgaudit.sql
```

---

## Agent VMs

Agent VMs need:

- Trust for internal TLS CA (or `-k` only in dev)
- `SAGE_BASE_URL=https://<sage-server-ip>:8743`
- Shared `api_key` for collaborative memory
- Local embedding model (`all-MiniLM-L6-v2`, 384 dims)

No PostgreSQL client required on agent VMs.
