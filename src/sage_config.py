"""SAGE server environment configuration and production startup guards (R8-S1).

Import this module before creating the FastAPI app. Production misconfigs fail
closed at import time rather than logging warnings only.
"""
from __future__ import annotations

import logging
import os

from pii_guard import PiiPolicy
from sage_guard import DEFAULT_POLICY

logger = logging.getLogger("sage")


def _require_dsn() -> str:
    dsn = os.getenv("SAGE_DSN", "postgresql://sage_app@localhost/sage")
    if not dsn or "://" not in dsn:
        raise SystemExit(f"SAGE_DSN must be a valid PostgreSQL connection string, got {dsn!r}")
    return dsn


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, str(default))
    try:
        return int(raw)
    except ValueError as exc:
        raise SystemExit(f"{name} must be an integer, got {raw!r}") from exc


SAGE_DSN = _require_dsn()
SAGE_HOST = os.getenv("SAGE_HOST", "127.0.0.1")
SAGE_PORT = _env_int("SAGE_PORT", 8744)
SAGE_WORKERS = _env_int("SAGE_WORKERS", 1)
SAGE_RATE_LIMIT_RPM = _env_int("SAGE_RATE_LIMIT_RPM", 1000)
SAGE_AUTH_FAILURE_LIMIT = _env_int("SAGE_AUTH_FAILURE_LIMIT", 50)
SAGE_LOG_LEVEL = os.getenv("SAGE_LOG_LEVEL", "INFO")
SAGE_ENV = os.getenv("SAGE_ENV", "development")
if SAGE_ENV not in {"development", "staging", "production"}:
    raise SystemExit(f"SAGE_ENV must be development|staging|production, got {SAGE_ENV!r}")
SAGE_PII_POLICY = DEFAULT_POLICY
SAGE_RATE_LIMIT_BACKEND = os.getenv("SAGE_RATE_LIMIT_BACKEND", "memory").strip().lower()
if SAGE_RATE_LIMIT_BACKEND not in {"memory", "postgres"}:
    raise SystemExit(
        f"SAGE_RATE_LIMIT_BACKEND must be memory|postgres, got {SAGE_RATE_LIMIT_BACKEND!r}"
    )

EMBEDDING_DIM = 384
EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
API_KEY_PREFIX_LEN = 16
MAX_METADATA_SIZE = 65536
MAX_BATCH_SIZE = 100
BATCH_STORE_CHUNK = 20
MAX_ATTACHMENT_SIZE = 10 * 1024 * 1024

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


def assert_production_config(
    *,
    sage_env: str | None = None,
    pii_policy: PiiPolicy | None = None,
    sage_host: str | None = None,
    verify_store_embeddings: str | None = None,
) -> None:
    """Fail closed on unsafe production operator settings."""
    env = sage_env if sage_env is not None else SAGE_ENV
    if env != "production":
        return
    policy = pii_policy if pii_policy is not None else SAGE_PII_POLICY
    host = sage_host if sage_host is not None else SAGE_HOST
    verify_raw = (
        verify_store_embeddings
        if verify_store_embeddings is not None
        else os.getenv("SAGE_VERIFY_STORE_EMBEDDINGS", "").strip().lower()
    )
    if policy == PiiPolicy.OFF:
        raise SystemExit("SAGE_PII_POLICY=off is not allowed when SAGE_ENV=production")
    if verify_raw == "off":
        raise SystemExit(
            "SAGE_VERIFY_STORE_EMBEDDINGS=off is not allowed when SAGE_ENV=production"
        )
    if host not in _LOOPBACK_HOSTS:
        raise SystemExit(
            f"SAGE_HOST={host!r} is not allowed in production; "
            "bind loopback (127.0.0.1) and terminate TLS at nginx"
        )
    logger.info("SAGE_ENV=production — startup guards passed")


def validate_workers(
    *,
    sage_workers: int | None = None,
    rate_limit_backend: str | None = None,
) -> None:
    """Worker count guard — shared backend required for SAGE_WORKERS > 1."""
    workers = sage_workers if sage_workers is not None else SAGE_WORKERS
    backend = rate_limit_backend if rate_limit_backend is not None else SAGE_RATE_LIMIT_BACKEND
    if workers > 1 and backend != "postgres":
        raise SystemExit(
            "SAGE_WORKERS > 1 requires SAGE_RATE_LIMIT_BACKEND=postgres. "
            "Use SAGE_WORKERS=1 with the default memory backend."
        )


assert_production_config()
validate_workers()
