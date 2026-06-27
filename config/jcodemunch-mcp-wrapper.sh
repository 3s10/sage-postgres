#!/bin/bash
# jcodemunch-mcp wrapper — keeps the MCP server running
# Watches ~/projects/sage-postgres-local for changes

REPO_PATH="/home/tristen/projects/sage-postgres-local"

while true; do
    echo "[$(date)] jcodemunch-mcp starting (watching $REPO_PATH)..."
    jcodemunch-mcp serve --transport stdio \
        --watcher \
        --watcher-path "$REPO_PATH" \
        --watcher-debounce 3000 \
        --log-level INFO
    EXIT=$?
    echo "[$(date)] jcodemunch-mcp exited with code $EXIT. Restarting in 2s..."
    sleep 2
done
