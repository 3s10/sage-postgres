#!/bin/bash
# update_connector.sh — pull latest sage-postgres and refresh Hermes client files.
#
# Run as the Hermes user on Linux/macOS:
#   bash client/hermes/update_connector.sh
#
# Overwrites ~/.hermes plugin + CLI files; leaves ~/.hermes/sage.env untouched.
# Restart Hermes afterward so MemoryProvider loads new Python code.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$REPO_ROOT"

echo "== git pull =="
git pull --ff-only origin main
git log -1 --oneline

echo "== reinstall connector =="
bash "$(dirname "$0")/install_connector.sh"

echo
echo "== next steps =="
echo "  1. Restart Hermes (e.g. systemctl --user restart hermes-gateway.service)"
echo "  2. Verify: ~/.hermes/bin/sage-memory health && hermes memory status"
echo
echo "Server-only deploys do not need this — restart sage-mcp on the SAGE host instead."
