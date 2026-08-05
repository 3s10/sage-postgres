#!/bin/bash
# Launch SAGE MCP on loopback. Prefer running from the repo root (or set SAGE_ROOT).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
ROOT="${SAGE_ROOT:-$ROOT}"
if [[ -f "$ROOT/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$ROOT/.env"
  set +a
fi
export PYTHONPATH="${ROOT}/src${PYTHONPATH:+:$PYTHONPATH}"
cd "$ROOT"
# ponytail: bind loopback by default; nginx terminates TLS on :8743 (see docs/INSTALL.md)
exec .venv/bin/python -m uvicorn sage_mcp_server:app \
  --host "${SAGE_HOST:-127.0.0.1}" \
  --port "${SAGE_PORT:-8744}" \
  --workers "${SAGE_WORKERS:-1}"
