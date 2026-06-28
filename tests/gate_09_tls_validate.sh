#!/bin/bash
# Gate 09: TLS Certificate Validation
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=gate_common.sh
source "$SCRIPT_DIR/gate_common.sh"

HOST="${SAGE_HOST:-$(hostname -f)}"
PORT=8743
echo "[Gate 09] TLS Certificate Validation ($HOST:$PORT)"

if ! command -v openssl &>/dev/null; then
    gate_skip "openssl not installed"
fi

CERT_INFO=$(echo | openssl s_client -connect "${HOST}:${PORT}" -servername "$HOST" 2>/dev/null | openssl x509 -noout -dates -subject -issuer 2>/dev/null || true)

if [ -z "$CERT_INFO" ]; then
    gate_skip "no TLS listener on ${HOST}:${PORT}"
fi

NOT_AFTER=$(echo "$CERT_INFO" | grep 'notAfter=' | sed 's/notAfter=//')
EXPIRY_EPOCH=$(date -d "$NOT_AFTER" +%s 2>/dev/null || date -j -f "%b %d %H:%M:%S %Y %Z" "$NOT_AFTER" +%s 2>/dev/null || echo "0")
NOW_EPOCH=$(date +%s)
DAYS_UNTIL_EXPIRY=$(( (EXPIRY_EPOCH - NOW_EPOCH) / 86400 ))

if [ "$DAYS_UNTIL_EXPIRY" -lt 30 ]; then
    echo "  FAIL: Certificate expires in ${DAYS_UNTIL_EXPIRY} days (target: >30)"
    exit 1
fi

echo "  PASS: Certificate valid for ${DAYS_UNTIL_EXPIRY} days"
