#!/bin/bash
set -a
source /home/tristen/sage-postgres/.env
set +a
export PYTHONPATH=/home/tristen/sage-postgres/src
cd /home/tristen/sage-postgres
exec .venv/bin/python -m uvicorn sage_mcp_server:app --host 0.0.0.0 --port 8744 --workers 1