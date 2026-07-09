#!/bin/bash
set -a
source /home/tristen/sage-postgres/.env
set +a
export PYTHONPATH=/home/tristen/sage-postgres/src
cd /home/tristen/sage-postgres
# ponytail: bind loopback by default; nginx terminates TLS on :8743 (see docs/INSTALL.md)
exec .venv/bin/python -m uvicorn sage_mcp_server:app \
  --host "${SAGE_HOST:-127.0.0.1}" \
  --port "${SAGE_PORT:-8744}" \
  --workers "${SAGE_WORKERS:-1}"