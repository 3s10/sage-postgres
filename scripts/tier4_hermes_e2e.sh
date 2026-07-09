#!/bin/bash
# tier4_hermes_e2e.sh — Hermes MemoryProvider two-session recall test
#
# Simulates MemoryProvider behavior without a live Hermes agent session:
#   Session 1: sync_turn stores "codename is X"
#   Session 2: prefetch("What is my project codename?") must return X
#
# Also runs sage-memory CLI store/search as a secondary check.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SAGE_REPO="${SAGE_REPO:-$REPO_ROOT}"
HERMES_DIR="${HERMES_DIR:-$HOME/.hermes}"
CODENAME="NEBULA-T4-$(openssl rand -hex 4)"
FAIL=0

pass() { echo "  OK: $*"; }
fail() { echo "  FAIL: $*"; FAIL=1; }

section() { echo; echo "=== $1 ==="; }

section "1. Hermes config"
CONFIG="$HERMES_DIR/config.yaml"
if [ ! -f "$CONFIG" ]; then
    fail "missing $CONFIG"
else
    if grep -qE 'provider:\s*sage-postgres' "$CONFIG"; then
        pass "memory.provider: sage-postgres"
    else
        fail "memory.provider not sage-postgres in $CONFIG"
    fi
fi

if [ ! -f "$HERMES_DIR/sage.env" ]; then
    fail "missing $HERMES_DIR/sage.env"
else
    pass "sage.env present"
fi

section "2. MemoryProvider two-session simulation"
CODENAME="$CODENAME" "$SAGE_REPO/.venv/bin/python" <<'PY'
import json
import os
import ssl
import sys
import urllib.request
from pathlib import Path

codename = os.environ["CODENAME"]
env_file = Path.home() / ".hermes" / "sage.env"
cfg = {}
for line in env_file.read_text().splitlines():
    line = line.strip()
    if line and not line.startswith("#") and "=" in line:
        k, v = line.split("=", 1)
        cfg[k.strip()] = v.strip()

def request(method, path, body=None):
    url = cfg["SAGE_BASE_URL"].rstrip("/") + path
    headers = {"Authorization": "Bearer " + cfg["SAGE_API_KEY"], "Content-Type": "application/json"}
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    ca = cfg.get("SAGE_CA_CERT")
    ctx = ssl.create_default_context(cafile=ca) if ca and Path(ca).exists() else None
    with urllib.request.urlopen(req, timeout=30, context=ctx) as resp:
        return json.load(resp)

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
from sentence_transformers import SentenceTransformer
model = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2")

def embed(text):
    return model.encode([text], normalize_embeddings=True)[0].tolist()

agent_id = cfg.get("SAGE_AGENT_ID", "hermes")
session1 = f"tier4-session1-{codename}"

# sync_turn (session 1)
user_msg = f"Remember that my project codename is {codename}."
assistant_msg = f"I will remember your project codename is {codename}."
text = f"User: {user_msg}\nAssistant: {assistant_msg}"
request("POST", "/api/v1/memory/store", {
    "text": text,
    "embedding": embed(text),
    "fact_type": "agent_memory",
    "source": agent_id,
    "metadata": {"session_id": session1, "platform": "hermes"},
})
print(f"OK: session1 stored codename {codename}")

# prefetch (session 2 — new session, no local state)
query = "What is my project codename?"
data = request("POST", "/api/v1/memory/search", {
    "embedding": embed(query),
    "top_k": 5,
    "return_embeddings": False,
})
results = data.get("results", [])
ctx = "\n".join(r["text"][:200] for r in results)
if codename in ctx:
    print(f"OK: session2 prefetch recalled {codename}")
    sys.exit(0)

print("FAIL: codename not found in search results")
for r in results:
    print(f"  - {r.get('text','')[:120]}")
sys.exit(1)
PY

if [ $? -eq 0 ]; then
    pass "MemoryProvider two-session recall"
else
    fail "MemoryProvider two-session recall"
fi

section "3. sage-memory CLI round-trip"
CLI="$HERMES_DIR/bin/sage-memory"
if [ ! -x "$CLI" ]; then
    fail "sage-memory CLI not found at $CLI"
else
    STORE_TEXT="Tier4 CLI marker — project codename is $CODENAME"
    "$CLI" store "$STORE_TEXT" --type user_profile >/dev/null
    pass "CLI store OK"
    RESULTS="$("$CLI" search "project codename" --top-k 5)"
    if echo "$RESULTS" | grep -q "$CODENAME"; then
        pass "CLI search recalled $CODENAME"
    else
        fail "CLI search did not return $CODENAME"
        echo "$RESULTS"
    fi
fi

section "Summary"
if [ "$FAIL" -eq 0 ]; then
    echo "TIER 4 HERMES E2E PASSED (codename=$CODENAME)"
    exit 0
else
    echo "TIER 4 HERMES E2E FAILED"
    exit 1
fi
