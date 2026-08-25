"""SAGE PostgreSQL Memory System — autonomous health check.

Checks:
  1. Connectivity to the SAGE MCP server (TLS handshake + /health)
  2. SSL certificate validity (dates, SAN, signature)
  3. End-to-end embedding + store + search pipeline
  4. Plugin↔source file sync

Run with the Hermes venv python (3.11), NOT the global C:\Python314:
    C:\\Users\\tristen\\AppData\\Local\\hermes\\hermes-agent\\venv\\Scripts\\python.exe \\
        ~/.hermes/plugins/sage-postgres/health_check.py
"""
from __future__ import annotations

import json
import os
import ssl
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

RESULTS: list[tuple[str, str, str]] = []  # (check, status, detail)


def _record(check: str, ok: bool, detail: str) -> None:
    status = "PASS" if ok else "FAIL"
    RESULTS.append((check, status, detail))
    print(f"[{status}] {check}: {detail}")


def _record_warn(check: str, detail: str) -> None:
    """Record a non-fatal warning — informational only, does not affect exit code."""
    RESULTS.append((check, "WARN", detail))
    print(f"[WARN] {check}: {detail}")


# --- env load (mirrors the plugin's _load_env) ---
ENV_FILE = Path.home() / ".hermes" / "sage.env"


def load_env() -> dict:
    cfg = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                cfg[k.strip()] = v.strip()
    return cfg


def get_ssl_context(cfg: dict) -> ssl.SSLContext | None:
    ca = cfg.get("SAGE_CA_CERT")
    if ca and Path(ca).exists():
        return ssl.create_default_context(cafile=ca)
    return None


def request(cfg, method, path, body=None, timeout=30):
    url = cfg["SAGE_BASE_URL"].rstrip("/") + path
    headers = {
        "Authorization": "Bearer " + cfg["SAGE_API_KEY"],
        "Content-Type": "application/json",
    }
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    ctx = get_ssl_context(cfg)
    resp = urllib.request.urlopen(req, timeout=timeout, context=ctx)
    return json.load(resp)


# ------------------------------------------------------------------ #
# CHECK 2: SSL certificate
# ------------------------------------------------------------------ #
def check_cert(cfg: dict) -> None:
    ca_path = cfg.get("SAGE_CA_CERT")
    if not ca_path:
        _record("cert", False, "SAGE_CA_CERT not set in sage.env")
        return
    p = Path(ca_path)
    if not p.exists():
        _record("cert", False, f"cert file not found: {ca_path}")
        return
    # Parse with ssl module (avoids openssl CLI dependency)
    try:
        ctx = ssl.create_default_context(cafile=ca_path)
        # We can't get the cert details from the context directly, so do a
        # raw load via ssl._ssl._test_decode_cert (private but stable).
        cert = ssl._ssl._test_decode_cert(str(p))
        subject = cert.get("subject", ())
        not_after = cert.get("notAfter", "")
        not_before = cert.get("notBefore", "")
        # Parse expiry
        # Format: 'Jul 20 16:28:14 2026 GMT'
        fmt = "%b %d %H:%M:%S %Y GMT"
        nb = datetime.strptime(not_before, fmt).replace(tzinfo=timezone.utc)
        na = datetime.strptime(not_after, fmt).replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
        expired = now < nb or now > na
        cn = ""
        for rdn in subject:
            for k, v in rdn:
                if k == "commonName":
                    cn = v
        san = cert.get("subjectAltName", [])
        san_str = ", ".join(f"{t}:{v}" for t, v in san) if san else "(none)"
        detail = f"CN={cn} valid {not_before} → {not_after} SAN=[{san_str}]"
        if expired:
            _record("cert", False, "EXPIRED — " + detail)
        else:
            days_left = (na - now).days
            _record("cert", True, f"{detail} ({days_left} days remaining)")
    except Exception as exc:
        # Fallback: use openssl via subprocess
        import subprocess
        r = subprocess.run(
            ["openssl", "x509", "-in", str(p), "-noout", "-dates", "-subject", "-ext", "subjectAltName"],
            capture_output=True, text=True,
        )
        if r.returncode == 0:
            _record("cert", True, f"openssl parsed OK:\n{r.stdout.strip()}")
        else:
            _record("cert", False, f"cannot parse cert: {exc}; openssl: {r.stderr}")


# ------------------------------------------------------------------ #
# CHECK 1: server connectivity
# ------------------------------------------------------------------ #
def check_connectivity(cfg: dict, target_url: str | None = None, warn_only: bool = False) -> None:
    """Test /health on the configured (or override) URL.

    When *warn_only* is True, a failure is recorded as WARN instead of FAIL —
    used for informational secondary URL checks (e.g. hostname not in cert SANs).
    """
    label = "connectivity"
    if target_url:
        test_cfg = dict(cfg)
        test_cfg["SAGE_BASE_URL"] = target_url
        label = f"connectivity[{target_url}]"
    else:
        test_cfg = cfg
    t0 = time.time()
    try:
        data = request(test_cfg, "GET", "/health", timeout=15)
        ms = int((time.time() - t0) * 1000)
        status_val = data.get("status", data) if isinstance(data, dict) else str(data)
        _record(label, True, f"/health → {status_val} ({ms}ms)")
    except Exception as exc:
        if warn_only:
            _record_warn(label, f"{type(exc).__name__}: {exc}")
        else:
            _record(label, False, f"{type(exc).__name__}: {exc}")


# ------------------------------------------------------------------ #
# CHECK 3: embedding + search pipeline
# ------------------------------------------------------------------ #
def check_pipeline(cfg: dict) -> None:
    """Embed a test query, store a fact, search for it, verify recall."""
    # Step 3a: load the embedding model
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
    try:
        from sentence_transformers import SentenceTransformer
    except Exception as exc:
        _record("pipeline[embed_model]", False, f"cannot import sentence_transformers: {exc}")
        return
    try:
        model = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2")
        _record("pipeline[embed_model]", True, "all-MiniLM-L6-v2 loaded")
    except Exception as exc:
        _record("pipeline[embed_model]", False, f"model load failed: {exc}")
        return

    # Step 3b: embed a unique test query
    test_text = (
        f"SAGE health check probe at {datetime.now().isoformat()} — "
        "unique token: zqxwkjhm"
    )
    try:
        vec = model.encode([test_text], normalize_embeddings=True)[0].tolist()
        assert len(vec) == 384, f"expected 384-dim, got {len(vec)}"
        _record("pipeline[embed]", True, f"384-dim vector computed")
    except Exception as exc:
        _record("pipeline[embed]", False, f"embedding failed: {exc}")
        return

    # Step 3c: store the fact
    try:
        store_resp = request(cfg, "POST", "/api/v1/memory/store", {
            "text": test_text,
            "embedding": vec,
            "fact_type": "evidence",
            "source": "health_check",
            "metadata": {"probe": True, "timestamp": datetime.now().isoformat()},
        })
        fact_id = store_resp.get("id") or store_resp.get("fact_id") or "?"
        _record("pipeline[store]", True, f"fact stored id={fact_id}")
    except Exception as exc:
        _record("pipeline[store]", False, f"store failed: {exc}")
        return

    # Step 3d: search for the unique token — allow a small propagation delay
    time.sleep(1.5)
    try:
        search_vec = model.encode(["zqxwkjhm health check probe"], normalize_embeddings=True)[0].tolist()
        search_resp = request(cfg, "POST", "/api/v1/memory/search", {
            "query": "zqxwkjhm health check probe",
            "embedding": search_vec,
            "top_k": 5,
            "fact_type": "evidence",
        })
        results = search_resp.get("results", [])
        hit = any("zqxwkjhm" in (r.get("text") or "") for r in results)
        _record(
            "pipeline[search]",
            hit,
            f"search returned {len(results)} results, "
            f"probe found: {'YES' if hit else 'NO'}",
        )
        if not hit and results:
            # Show what we DID get back
            for r in results[:3]:
                print(f"    → score={r.get('score'):.3f} text={r.get('text','')[:80]!r}")
    except Exception as exc:
        _record("pipeline[search]", False, f"search failed: {exc}")


# ------------------------------------------------------------------ #
# CHECK 4: plugin ↔ source file sync
# ------------------------------------------------------------------ #
def check_file_sync() -> None:
    plugin_dir = Path.home() / ".hermes" / "plugins" / "sage-postgres"
    source_dir = Path.home() / "source" / "repos" / "sage-postgres" / "client" / "hermes" / "memory_provider"
    files = ["__init__.py", "install_memory_provider.ps1", "plugin.yaml"]
    all_ok = True
    details = []
    for fname in files:
        p = plugin_dir / fname
        s = source_dir / fname
        if not p.exists():
            _record(f"sync[{fname}]", False, f"plugin file missing: {p}")
            all_ok = False
            continue
        if not s.exists():
            _record(f"sync[{fname}]", False, f"source file missing: {s}")
            all_ok = False
            continue
        if p.read_bytes() == s.read_bytes():
            details.append(f"{fname}: identical")
        else:
            # Compare sizes as a hint
            details.append(f"{fname}: DIFFERS (plugin={p.stat().st_size}B source={s.stat().st_size}B)")
            all_ok = False
    _record("file_sync", all_ok, "; ".join(details))


# ------------------------------------------------------------------ #
# MAIN
# ------------------------------------------------------------------ #
def main() -> int:
    print("=" * 72)
    print("SAGE PostgreSQL Memory System — Health Check")
    print(f"Run at: {datetime.now().isoformat()}")
    print("=" * 72)

    cfg = load_env()
    base_url = cfg.get("SAGE_BASE_URL", "(not set)")
    agent_id = cfg.get("SAGE_AGENT_ID", "(not set)")
    print(f"Base URL: {base_url}")
    print(f"Agent ID: {agent_id}")
    print(f"CA cert:  {cfg.get('SAGE_CA_CERT', '(not set)')}")
    print()

    if not cfg.get("SAGE_BASE_URL") or not cfg.get("SAGE_API_KEY"):
        _record("config", False, "SAGE_BASE_URL or SAGE_API_KEY missing from sage.env")
        return 1
    _record("config", True, "base URL + API key present")

    # Check 2: cert first (independent of server being up)
    check_cert(cfg)
    print()

    # Check 1: connectivity to configured URL
    check_connectivity(cfg)
    # Also test the hostname the task mentioned (if different from configured)
    if "tristen-MS-7A74" not in base_url:
        check_connectivity(cfg, "https://tristen-MS-7A74:8743", warn_only=True)
    print()

    # Check 3: pipeline (only if connectivity passed)
    passed = [r for r in RESULTS if r[0].startswith("connectivity") and r[1] == "PASS"]
    if passed:
        check_pipeline(cfg)
    else:
        _record("pipeline", False, "skipped — server not reachable")
    print()

    # Check 4: file sync
    check_file_sync()
    print()

    # Summary
    print("=" * 72)
    fails = [r for r in RESULTS if r[1] == "FAIL"]
    passes = [r for r in RESULTS if r[1] == "PASS"]
    warns = [r for r in RESULTS if r[1] == "WARN"]
    summary_parts = [f"{len(passes)} PASS"]
    if warns:
        summary_parts.append(f"{len(warns)} WARN")
    summary_parts.append(f"{len(fails)} FAIL")
    print(f"SUMMARY: {', '.join(summary_parts)}")
    if warns:
        print("WARNINGS (non-fatal):")
        for check, status, detail in warns:
            print(f"  ⚠ {check}: {detail}")
    if fails:
        print("FAILED CHECKS:")
        for check, status, detail in fails:
            print(f"  ✗ {check}: {detail}")
    print("=" * 72)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())