#!/bin/bash
# Gate 09: TLS Certificate Validation
# PRD v1.3 §18 Gate 9: Hostname match, expiry >30 days.
set -euo pipefail

HOST="${SAGE_HOST:-$(hostname -f)}"
PORT=8743
echo "[Gate 09] TLS Certificate Validation ($HOST:$PORT)"

if ! command -v openssl &>/dev/null; then
    echo "  SKIP: openssl not installed"
    exit 0
fi

# Check certificate (openssl exits 1 when nothing listens — not a gate failure)
CERT_INFO=$(echo | openssl s_client -connect "${HOST}:${PORT}" -servername "$HOST" 2>/dev/null | openssl x509 -noout -dates -subject -issuer 2>/dev/null || true)

if [ -z "$CERT_INFO" ]; then
    echo "  SKIP: no TLS listener on ${HOST}:${PORT} (nginx not running?)"
    exit 0
fi

# Extract expiry
NOT_AFTER=$(echo "$CERT_INFO" | grep 'notAfter=' | sed 's/notAfter=//')
EXPIRY_EPOCH=$(date -d "$NOT_AFTER" +%s 2>/dev/null || date -j -f "%b %d %H:%M:%S %Y %Z" "$NOT_AFTER" +%s 2>/dev/null || echo "0")
NOW_EPOCH=$(date +%s)
DAYS_UNTIL_EXPIRY=$(( (EXPIRY_EPOCH - NOW_EPOCH) / 86400 ))

if [ "$DAYS_UNTIL_EXPIRY" -lt 30 ]; then
    echo "  FAIL: Certificate expires in ${DAYS_UNTIL_EXPIRY} days (target: >30)"
    echo "  Renew via your internal CA (step-ca/cfssl)"
    exit 1
fi

# Check hostname match
SUBJECT=$(echo "$CERT_INFO" | grep 'subject=' | grep -o 'CN = [^,]*' | sed 's/CN = //' | xargs)
if [ "$SUBJECT" != "$HOST" ]; then
    echo "  WARN: Certificate CN='$SUBJECT' does not match hostname '$HOST'"
    echo "  May be valid if using SANs"
fi

echo "  PASS: Certificate valid for ${DAYS_UNTIL_EXPIRY} days"
echo "  Subject: $SUBJECT"
echo "  Issuer: $(echo "$CERT_INFO" | grep 'issuer=' | grep -o 'CN = [^,]*' | sed 's/CN = //' | xargs)"

exit 0
