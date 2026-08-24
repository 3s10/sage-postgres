#!/usr/bin/env python
"""SAGE postgres memory system health check — full pipeline version.

Uses the Hermes venv Python (3.11) which has working numpy.
Tests: cert validity, connectivity, embedding+store+search, plugin sync.
"""
import os
import sys
import ssl
import socket
import hashlib
import json
import time
import subprocess
import urllib.request
import urllib.error
from pathlib import Path
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
ENV_PATH = Path.home() / ".hermes" / "sage.env"
CERT_PATH = Path.home() / ".hermes" / "certs" / "sage-mcp.crt"
PLUGIN_DIR = Path.home() / ".hermes" / "plugins" / "sage-postgres"
SOURCE_DIR = Path.home() / "source" / "repos" / "sage-postgres" / "client" / "hermes" / "memory_provider"

def load_env(path):
    env = {}
    if not path.exists():
        return env
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip()
    return env

ENV = load_env(ENV_PATH)
BASE_URL = ENV.get("SAGE_BASE_URL", "").rstrip("/")
API_KEY = ENV.get("SAGE_API_KEY", "")
AGENT_ID = ENV.get("SAGE_AGENT_ID", "hermes-windows")
CA_CERT_RAW = ENV.get("SAGE_CA_CERT", str(CERT_PATH))
# Fix Windows escaped backslashes in env file
CA_CERT = CA_CERT_RAW.replace("\\\\", "\\")

results = []
overall_ok = True

def report(check_id, status, detail, fix=None):
    global overall_ok
    if status == "FAIL":
        overall_ok = False
    results.append({"check": check_id, "status": status, "detail": detail, "fix": fix})
    tag = "PASS" if status == "PASS" else ("FAIL" if status == "FAIL" else "WARN")
    print(f"[{tag}] {check_id}: {detail}")
    if fix:
        print(f"       FIX: {fix}")

def make_ssl_ctx():
    ctx = ssl.create_default_context(cafile=CA_CERT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_REQUIRED
    return ctx

def add_auth(req):
    """Add Bearer auth — SAGE memory endpoints require Authorization header, not X-API-Key."""
    req.add_header("Authorization", "Bearer " + API_KEY)
    req.add_header("Content-Type", "application/json")
    return req

# ---------------------------------------------------------------------------
# Check 1: SSL certificate validity
# ---------------------------------------------------------------------------
def check_cert():
    cert_path = Path(CA_CERT)
    if not cert_path.exists():
        report("cert_exists", "FAIL", f"Certificate not found at {cert_path}")
        return None
    try:
        r = subprocess.run(
            ["openssl", "x509", "-enddate", "-noout", "-in", str(cert_path)],
            capture_output=True, text=True, timeout=10,
        )
        if r.returncode != 0:
            report("cert_validity", "WARN", f"openssl could not parse cert: {r.stderr[:100]}")
            return None
        end_str = r.stdout.strip().split("=", 1)[1]
        not_after = datetime.strptime(end_str, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
        days_left = (not_after - now).days
        if days_left < 0:
            report("cert_validity", "FAIL", f"EXPIRED {abs(days_left)} days ago (notAfter={end_str})")
        elif days_left < 30:
            report("cert_validity", "WARN", f"Expires in {days_left} days (notAfter={end_str})")
        else:
            report("cert_validity", "PASS", f"Valid for {days_left} more days (notAfter={end_str})")
        return days_left
    except FileNotFoundError:
        # Fallback: just verify it parses with ssl
        try:
            ssl.PEM_cert_to_DER_cert(cert_path.read_text())
            report("cert_validity", "WARN", "openssl CLI not found; cert parses in Python ssl only")
        except Exception as e:
            report("cert_validity", "FAIL", f"Cert parse error: {e}")
    except Exception as e:
        report("cert_validity", "WARN", f"Could not check expiry: {e}")
    return None

# ---------------------------------------------------------------------------
# Check 2: Connectivity
# ---------------------------------------------------------------------------
def check_connectivity():
    if not BASE_URL:
        report("config", "FAIL", "SAGE_BASE_URL not set")
        return None

    ctx = make_ssl_ctx()
    health_url = BASE_URL + "/health"
    req = urllib.request.Request(health_url, method="GET")
    req.add_header("Authorization", "Bearer " + API_KEY)
    try:
        t0 = time.time()
        with urllib.request.urlopen(req, timeout=10, context=ctx) as resp:
            body = resp.read(4096).decode(errors="replace")
            elapsed = time.time() - t0
        report("connectivity", "PASS",
               f"GET /health -> {resp.status} in {elapsed:.2f}s: {body[:200]}")
        return BASE_URL
    except urllib.error.HTTPError as e:
        body = ""
        try: body = e.read(4096).decode(errors="replace")
        except: pass
        report("connectivity", "FAIL", f"HTTP {e.code}: {body[:200]}")
    except ssl.SSLCertVerificationError as e:
        report("connectivity", "FAIL", f"SSL verification failed: {e}")
    except Exception as e:
        report("connectivity", "FAIL", f"{type(e).__name__}: {e}")
    return None

# ---------------------------------------------------------------------------
# Check 3: Readiness + stats
# ---------------------------------------------------------------------------
def check_ready_stats(base_url):
    ctx = make_ssl_ctx()
    # /ready
    req = urllib.request.Request(base_url + "/ready", method="GET")
    req.add_header("Authorization", "Bearer " + API_KEY)
    try:
        with urllib.request.urlopen(req, timeout=10, context=ctx) as resp:
            body = resp.read(4096).decode(errors="replace")
        report("readiness", "PASS", f"GET /ready -> {resp.status}: {body[:200]}")
    except Exception as e:
        report("readiness", "WARN", f"GET /ready failed: {type(e).__name__}: {e}")

    # /api/v1/stats
    req = urllib.request.Request(base_url + "/api/v1/stats", method="GET")
    req.add_header("Authorization", "Bearer " + API_KEY)
    try:
        with urllib.request.urlopen(req, timeout=10, context=ctx) as resp:
            body = resp.read(4096).decode(errors="replace")
        data = json.loads(body)
        report("stats", "PASS", f"GET /api/v1/stats -> {resp.status}: {json.dumps(data)[:300]}")
    except Exception as e:
        report("stats", "WARN", f"GET /api/v1/stats failed: {type(e).__name__}: {e}")

# ---------------------------------------------------------------------------
# Check 4: Embedding + store + search pipeline
# ---------------------------------------------------------------------------
def check_pipeline(base_url):
    ctx = make_ssl_ctx()

    # Step 4a: Compute embedding locally with sentence-transformers
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError as e:
        report("embedding_model", "FAIL", f"sentence-transformers not importable: {e}")
        return
    except Exception as e:
        report("embedding_model", "FAIL", f"Import error: {type(e).__name__}: {e}")
        return

    try:
        model = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2")
    except Exception as e:
        report("embedding_model", "FAIL", f"Could not load all-MiniLM-L6-v2: {type(e).__name__}: {e}")
        return

    test_text = f"SAGE health check probe at {datetime.now(timezone.utc).isoformat()}"
    try:
        vec = model.encode([test_text], normalize_embeddings=True)[0].tolist()
    except Exception as e:
        report("embedding_model", "FAIL", f"Embedding computation failed: {type(e).__name__}: {e}")
        return

    dim = len(vec)
    if dim != 384:
        report("embedding_model", "FAIL", f"Expected 384-dim, got {dim}-dim")
        return
    report("embedding_model", "PASS", f"all-MiniLM-L6-v2 loaded, produced {dim}-dim normalized vector")

    # Step 4b: Store the embedding via POST /api/v1/memory/store
    store_url = base_url + "/api/v1/memory/store"
    store_payload = json.dumps({
        "text": test_text,
        "embedding": vec,
        "fact_type": "fact",
        "source": "cron_health_check",
        "confidence": 1.0,
        "metadata": {
            "agent_id": AGENT_ID,
            "health_check": True,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        },
    }).encode()

    req = urllib.request.Request(store_url, data=store_payload, method="POST")
    req.add_header("Authorization", "Bearer " + API_KEY)
    req.add_header("Content-Type", "application/json")

    stored_fact_id = None
    try:
        t0 = time.time()
        with urllib.request.urlopen(req, timeout=30, context=ctx) as resp:
            body = resp.read(65536).decode(errors="replace")
            elapsed = time.time() - t0
        data = json.loads(body)
        stored_fact_id = data.get("fact_id") or data.get("id")
        report("store", "PASS",
               f"POST /api/v1/memory/store -> {resp.status} in {elapsed:.2f}s, fact_id={stored_fact_id}")
    except urllib.error.HTTPError as e:
        body = ""
        try: body = e.read(4096).decode(errors="replace")
        except: pass
        report("store", "FAIL", f"POST /api/v1/memory/store -> HTTP {e.code}: {body[:300]}")
        return
    except Exception as e:
        report("store", "FAIL", f"Store failed: {type(e).__name__}: {e}")
        return

    # Step 4c: Search for the stored fact via POST /api/v1/memory/search
    search_url = base_url + "/api/v1/memory/search"
    search_payload = json.dumps({
        "query": "SAGE health check probe",
        "embedding": vec,
        "top_k": 5,
    }).encode()

    req = urllib.request.Request(search_url, data=search_payload, method="POST")
    req.add_header("Authorization", "Bearer " + API_KEY)
    req.add_header("Content-Type", "application/json")

    try:
        t0 = time.time()
        with urllib.request.urlopen(req, timeout=30, context=ctx) as resp:
            body = resp.read(65536).decode(errors="replace")
            elapsed = time.time() - t0
        data = json.loads(body)
        n_results = len(data.get("results", data.get("matches", [])))
        # Check if our probe fact is in the results
        found_probe = False
        for r in data.get("results", data.get("matches", [])):
            r_text = r.get("text", r.get("content", ""))
            if "health check probe" in r_text.lower():
                found_probe = True
                break
        if found_probe:
            report("search", "PASS",
                   f"POST /api/v1/memory/search -> {resp.status} in {elapsed:.2f}s, "
                   f"{n_results} results, probe fact FOUND in results")
        else:
            report("search", "WARN",
                   f"POST /api/v1/memory/search -> {resp.status} in {elapsed:.2f}s, "
                   f"{n_results} results, but probe fact NOT in top-{5}")
    except urllib.error.HTTPError as e:
        body = ""
        try: body = e.read(4096).decode(errors="replace")
        except: pass
        report("search", "FAIL", f"POST /api/v1/memory/search -> HTTP {e.code}: {body[:300]}")
    except Exception as e:
        report("search", "FAIL", f"Search failed: {type(e).__name__}: {e}")

    # Step 4d: Clean up — delete the probe fact
    if stored_fact_id:
        del_url = base_url + f"/api/v1/memory/facts/{stored_fact_id}"
        req = urllib.request.Request(del_url, method="DELETE")
        req.add_header("Authorization", "Bearer " + API_KEY)
        try:
            with urllib.request.urlopen(req, timeout=10, context=ctx) as resp:
                report("cleanup", "PASS", f"DELETE fact {stored_fact_id} -> {resp.status}")
        except Exception as e:
            report("cleanup", "WARN", f"Could not delete probe fact {stored_fact_id}: {type(e).__name__}: {e}")

# ---------------------------------------------------------------------------
# Check 5: Plugin files match source
# ---------------------------------------------------------------------------
def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()

def check_plugin_sync():
    if not PLUGIN_DIR.exists():
        report("plugin_dir", "FAIL", f"Plugin directory not found: {PLUGIN_DIR}")
        return
    if not SOURCE_DIR.exists():
        report("source_dir", "FAIL", f"Source directory not found: {SOURCE_DIR}")
        return

    compare_files = ["__init__.py", "cron_health_check.py", "health_check.py", "plugin.yaml", "install_memory_provider.ps1"]
    mismatches = []
    matches = []
    missing_in_plugin = []
    missing_in_source = []

    for fname in compare_files:
        plugin_file = PLUGIN_DIR / fname
        source_file = SOURCE_DIR / fname
        if not plugin_file.exists() and not source_file.exists():
            continue
        if not plugin_file.exists():
            missing_in_plugin.append(fname)
            continue
        if not source_file.exists():
            missing_in_source.append(fname)
            continue
        ph = file_sha256(plugin_file)
        sh = file_sha256(source_file)
        if ph == sh:
            matches.append(f"{fname} ({ph[:12]})")
        else:
            mismatches.append(f"{fname}: plugin={ph[:12]} vs source={sh[:12]}")

    if mismatches:
        report("plugin_sync", "FAIL", f"{len(mismatches)} file(s) differ: {'; '.join(mismatches)}")
    elif missing_in_plugin or missing_in_source:
        parts = []
        if missing_in_plugin: parts.append(f"missing in plugin: {missing_in_plugin}")
        if missing_in_source: parts.append(f"missing in source: {missing_in_source}")
        report("plugin_sync", "WARN", "; ".join(parts))
    else:
        report("plugin_sync", "PASS", f"All {len(matches)} tracked files match: {', '.join(matches)}")

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
print("=" * 70)
print("SAGE Postgres Memory System — Full Health Check")
print(f"Timestamp: {datetime.now(timezone.utc).isoformat()}")
print(f"Python:    {sys.version.split()[0]}")
print(f"Config:    {ENV_PATH}")
print(f"Base URL:  {BASE_URL}")
print(f"CA Cert:   {CA_CERT}")
print("=" * 70)
print()

check_cert()
check_connectivity()

base = BASE_URL
if base:
    check_ready_stats(base)
    check_pipeline(base)

check_plugin_sync()

# Summary
print()
print("=" * 70)
passed = sum(1 for r in results if r["status"] == "PASS")
warned = sum(1 for r in results if r["status"] == "WARN")
failed = sum(1 for r in results if r["status"] == "FAIL")
print(f"SUMMARY: {passed} PASS, {warned} WARN, {failed} FAIL ({len(results)} total)")
if overall_ok:
    print("OVERALL: ALL CRITICAL CHECKS PASSED")
else:
    print("OVERALL: ISSUES DETECTED — see above")
print("=" * 70)

sys.exit(0 if overall_ok else 1)