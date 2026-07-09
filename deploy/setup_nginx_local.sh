#!/bin/bash
# setup_nginx_local.sh — one-shot root setup for the nginx TLS front (:8743)
# on a local/interim SAGE host. Run with sudo:
#   sudo bash deploy/setup_nginx_local.sh
#
# - Generates a self-signed cert (SAN: host LAN IP + sage-mcp.local) if absent
# - Installs config/sage_nginx.conf -> /etc/nginx/conf.d/sage-mcp.conf
# - Copies the cert somewhere user-readable for client pinning
# - Opens 8743 from the LAN subnet in ufw (if ufw is active)
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CRT=/etc/ssl/certs/sage-mcp.crt
KEY=/etc/ssl/private/sage-mcp.key
LAN_IP="${SAGE_LAN_IP:-$(ip -4 route get 1.1.1.1 | awk '{print $7; exit}')}"
LAN_SUBNET="${SAGE_LAN_SUBNET:-$(ip -4 addr show | awk -v ip="$LAN_IP" '$2 ~ ip {print $2}' | head -1)}"
PIN_DIR="${SAGE_CERT_PIN_DIR:-$HOME/.hermes/certs}"
[ -n "${SUDO_USER:-}" ] && PIN_DIR="/home/$SUDO_USER/.hermes/certs"

echo "LAN IP: $LAN_IP  subnet: ${LAN_SUBNET:-unknown}"

# An ad hoc nginx (started with -p <repo>/nginx/) may already hold :8743;
# stop it so the systemd-managed distro nginx can take the port.
ADHOC_PID="$REPO_ROOT/nginx/nginx.pid"
if [ -f "$ADHOC_PID" ] && kill -0 "$(cat "$ADHOC_PID")" 2>/dev/null; then
    echo "Stopping ad hoc nginx (pid $(cat "$ADHOC_PID"))..."
    nginx -c "$REPO_ROOT/nginx/conf/nginx.conf" -p "$REPO_ROOT/nginx/" -s quit || kill "$(cat "$ADHOC_PID")"
    sleep 1
fi

if [ ! -f "$CRT" ] || [ ! -f "$KEY" ]; then
    echo "Generating self-signed cert (SAN: IP:$LAN_IP, DNS:sage-mcp.local)..."
    openssl req -x509 -newkey rsa:4096 -sha256 -days 825 -nodes \
        -keyout "$KEY" -out "$CRT" \
        -subj "/CN=sage-mcp.local" \
        -addext "subjectAltName=DNS:sage-mcp.local,IP:$LAN_IP,IP:127.0.0.1"
    chmod 600 "$KEY"
else
    echo "Cert already present, keeping it."
fi

install -m 644 "$REPO_ROOT/config/sage_nginx.conf" /etc/nginx/conf.d/sage-mcp.conf
nginx -t
systemctl reload nginx
systemctl enable --now nginx >/dev/null

if [ -n "${SUDO_USER:-}" ]; then
    install -d -o "$SUDO_USER" -g "$SUDO_USER" "$PIN_DIR"
    install -m 644 -o "$SUDO_USER" -g "$SUDO_USER" "$CRT" "$PIN_DIR/sage-mcp.crt"
    echo "Cert pinned copy: $PIN_DIR/sage-mcp.crt"
fi

if systemctl is-active --quiet ufw && [ -n "${LAN_SUBNET:-}" ]; then
    ufw allow from "$LAN_SUBNET" to any port 8743 proto tcp comment 'SAGE HTTPS' || true
    echo "ufw: allowed $LAN_SUBNET -> 8743/tcp"
fi

echo
echo "Done. Verify with:"
echo "  curl --cacert $PIN_DIR/sage-mcp.crt https://$LAN_IP:8743/health"
