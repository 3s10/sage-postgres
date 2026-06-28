# Deploy artifacts

Canonical infrastructure configs live in `../config/`:

- `config/sage_nginx.conf` — TLS reverse proxy
- `config/sage-mcp.service` — systemd unit

pgAudit cluster configuration is **manual** (see `schema/02_pgaudit.sql` and docs).
