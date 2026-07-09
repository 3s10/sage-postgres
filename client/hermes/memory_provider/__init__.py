"""SAGE PostgreSQL MemoryProvider for Hermes Agent.

Connects to the SAGE MCP server (local or remote) via HTTP API.
Reads SAGE_BASE_URL / SAGE_API_KEY / SAGE_AGENT_ID from ~/.hermes/sage.env.
Embeddings computed client-side with all-MiniLM-L6-v2 (384-dim) per SAGE design.

Usage:
    Set ``memory.provider: sage-postgres`` in ``~/.hermes/config.yaml``.
    Credentials live in ``~/.hermes/sage.env`` (mode 600).

    Windows with self-signed certs:
        SAGE_CA_CERT=C:\\Users\\<you>\\.hermes\\certs\\sage-mcp.crt

    Linux on the SAGE host:
        SAGE_BASE_URL=http://127.0.0.1:8744

    Remote agents:
        SAGE_BASE_URL=https://<sage-host>:8743
"""
from __future__ import annotations

import json
import logging
import os
import ssl
import urllib.request
from pathlib import Path
from typing import Any, Dict, List

from agent.memory_provider import MemoryProvider

logger = logging.getLogger(__name__)

ENV_FILE = Path.home() / ".hermes" / "sage.env"
EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
EMBEDDING_DIM = 384


def _load_env() -> dict:
    cfg = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                cfg[k.strip()] = v.strip()
    for k in ("SAGE_BASE_URL", "SAGE_API_KEY", "SAGE_AGENT_ID", "SAGE_CA_CERT"):
        if os.environ.get(k):
            cfg[k] = os.environ[k]
    return cfg


def _get_ssl_context(cfg: dict) -> ssl.SSLContext | None:
    ca_cert = cfg.get("SAGE_CA_CERT")
    if ca_cert and Path(ca_cert).exists():
        ctx = ssl.create_default_context(cafile=ca_cert)
        return ctx
    return None


def _request(cfg: dict, method: str, path: str, body: dict | None = None):
    url = cfg["SAGE_BASE_URL"].rstrip("/") + path
    headers = {"Authorization": "Bearer " + cfg["SAGE_API_KEY"], "Content-Type": "application/json"}
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    ssl_ctx = _get_ssl_context(cfg)
    resp = urllib.request.urlopen(req, timeout=30, context=ssl_ctx)
    return json.load(resp)


class SagePostgresMemoryProvider(MemoryProvider):
    """Hermes MemoryProvider backed by SAGE PostgreSQL service."""

    @property
    def name(self) -> str:
        return "sage-postgres"

    def __init__(self) -> None:
        self._cfg = None
        self._agent_id = "hermes"
        self._embed_model = None

    def _ensure_embed_model(self):
        """Lazy-load sentence-transformers model once."""
        if self._embed_model is not None:
            return self._embed_model
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
        from sentence_transformers import SentenceTransformer
        self._embed_model = SentenceTransformer(EMBEDDING_MODEL)
        return self._embed_model

    def _embed(self, text: str) -> List[float]:
        model = self._ensure_embed_model()
        return model.encode([text], normalize_embeddings=True)[0].tolist()

    def is_available(self) -> bool:
        try:
            cfg = _load_env()
            if not cfg.get("SAGE_BASE_URL") or not cfg.get("SAGE_API_KEY"):
                return False
            _request(cfg, "GET", "/health")
            return True
        except Exception:
            return False

    def initialize(self, session_id: str, **kwargs) -> None:
        self._cfg = _load_env()
        self._agent_id = self._cfg.get("SAGE_AGENT_ID", "hermes")
        logger.info("SAGE Postgres memory provider initialized (session %s)", session_id)

    def system_prompt_block(self) -> str:
        return (
            "Your long-term memory is stored in a shared SAGE PostgreSQL service. "
            "Relevant facts are retrieved automatically before each turn."
        )

    def prefetch(self, query: str, *, session_id: str = "") -> str:
        if not self._cfg:
            return ""
        try:
            embedding = self._embed(query)
            data = _request(self._cfg, "POST", "/api/v1/memory/search", {
                "embedding": embedding,
                "top_k": 5,
                "return_embeddings": False,
            })
            results = data.get("results", [])
            if not results:
                return ""
            lines = ["## SAGE Memory Context\n"]
            for r in results:
                lines.append(f"- {r['text'][:200]} (src: {r.get('source','unknown')})")
            return "\n".join(lines)
        except Exception as exc:
            logger.debug("SAGE prefetch failed: %s", exc)
            return ""

    def sync_turn(self, user_content: str, assistant_content: str, *, session_id: str = "") -> None:
        if not self._cfg:
            return
        try:
            text = f"User: {user_content}\nAssistant: {assistant_content}"
            embedding = self._embed(text)
            _request(self._cfg, "POST", "/api/v1/memory/store", {
                "text": text,
                "embedding": embedding,
                "fact_type": "agent_memory",
                "source": self._agent_id,
                "metadata": {"session_id": session_id or "", "platform": "hermes"},
            })
        except Exception as exc:
            logger.debug("SAGE sync_turn failed: %s", exc)

    def get_tool_schemas(self) -> List[Dict[str, Any]]:
        return []

    def shutdown(self) -> None:
        pass

    def on_session_end(self, messages: List[Dict[str, Any]]) -> None:
        pass

    def on_memory_write(
        self,
        action: str,
        target: str,
        content: str,
        metadata: Dict[str, Any] | None = None,
    ) -> None:
        if not self._cfg or not content.strip():
            return
        try:
            text = f"Memory write ({action} to {target}): {content}"
            embedding = self._embed(text)
            _request(self._cfg, "POST", "/api/v1/memory/store", {
                "text": text,
                "embedding": embedding,
                "fact_type": "agent_memory",
                "source": self._agent_id,
                "metadata": metadata or {},
            })
        except Exception as exc:
            logger.debug("SAGE on_memory_write failed: %s", exc)


def register(ctx) -> None:
    ctx.register_memory_provider(SagePostgresMemoryProvider())
