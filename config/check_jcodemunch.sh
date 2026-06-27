#!/bin/bash
# Startup check: ensure jcodemunch-mcp is running for SAGE project

SERVICE="jcodemunch-mcp.service"

if ! systemctl --user is-active --quiet "$SERVICE"; then
    echo "[jcodemunch] $SERVICE not running. Restarting..."
    systemctl --user restart "$SERVICE"
    sleep 2
    if systemctl --user is-active --quiet "$SERVICE"; then
        echo "[jcodemunch] $SERVICE restarted successfully."
    else
        echo "[jcodemunch] FAILED to restart $SERVICE. Check journalctl --user -u $SERVICE"
    fi
else
    echo "[jcodemunch] $SERVICE is running."
fi
