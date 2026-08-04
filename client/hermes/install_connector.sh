#!/bin/bash
# install_connector.sh — install the SAGE memory connector into a Hermes agent
# on Linux/macOS. Run as the user that runs Hermes (no sudo needed):
#   bash client/hermes/install_connector.sh
#
# Installs:
#   ~/.hermes/bin/sage-memory                       CLI (shebang set to $PYTHON)
#   ~/.hermes/plugins/sage-memory/                  plugin manifest
#   ~/.hermes/skills/memory/sage-memory/SKILL.md    agent-facing skill
#   ~/.hermes/sage.env                              credentials (template, if absent)
#
# PYTHON must have `requests` and `sentence-transformers` installed; defaults
# to this repo's .venv if present, else python3 on PATH.
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SRC/../.." && pwd)"
HERMES="${HERMES_DIR:-$HOME/.hermes}"
PYTHON="${PYTHON:-}"

if [ -z "$PYTHON" ]; then
    if [ -x "$REPO_ROOT/.venv/bin/python" ]; then
        PYTHON="$REPO_ROOT/.venv/bin/python"
    else
        PYTHON="$(command -v python3)"
    fi
fi

echo "Hermes dir: $HERMES"
echo "Python:     $PYTHON"
"$PYTHON" -c "import requests, sentence_transformers" 2>/dev/null || {
    echo "ERROR: $PYTHON lacks requests and/or sentence-transformers." >&2
    echo "Install them or set PYTHON=/path/to/python and re-run." >&2
    exit 1
}

install -d "$HERMES/bin" "$HERMES/plugins/sage-memory" "$HERMES/skills/memory/sage-memory" "$HERMES/certs" "$HERMES/plugins/sage-postgres"

sed "1s|.*|#!$PYTHON|" "$SRC/sage-memory" > "$HERMES/bin/sage-memory"
chmod 755 "$HERMES/bin/sage-memory"
install -m 644 "$SRC/plugin.yaml" "$SRC/sage_memory_skill.yaml" "$HERMES/plugins/sage-memory/"
install -m 644 "$SRC/SKILL.md" "$HERMES/skills/memory/sage-memory/SKILL.md"

# Install MemoryProvider plugin (automatic turn-by-turn ingestion)
install -m 644 "$SRC/memory_provider/__init__.py" "$HERMES/plugins/sage-postgres/__init__.py"
install -m 644 "$SRC/memory_provider/plugin.yaml" "$HERMES/plugins/sage-postgres/plugin.yaml"

if [ ! -f "$HERMES/sage.env" ]; then
    install -m 600 "$SRC/sage.env.example" "$HERMES/sage.env"
    echo "Created $HERMES/sage.env from template — EDIT IT (base URL + API key)."
else
    echo "$HERMES/sage.env already exists, leaving it untouched."
fi

echo
echo "Done. Next steps:"
echo "  1. Edit $HERMES/sage.env if needed (SAGE_BASE_URL, SAGE_API_KEY, SAGE_AGENT_ID)"
echo "  2. hermes config set memory.provider sage-postgres"
echo "  3. Restart Hermes (e.g. systemctl --user restart hermes-gateway.service)"
echo
echo "Verify:"
echo "  $HERMES/bin/sage-memory health"
echo "  hermes memory status"
echo
echo "Update later: bash client/hermes/update_connector.sh  (see client/hermes/INSTALL.md)"
