"""Minimal OpenAI-compatible chat client for the local LLM (Lemonade).

Used only by the consolidation worker (never in a request path). stdlib-only
so the worker stays testable — tests inject a fake in place of chat_json.

Env:
  SAGE_LLM_URL        e.g. http://127.0.0.1:8000/v1/chat/completions (required)
  SAGE_LLM_MODEL      model name passed through (required)
  SAGE_LLM_TIMEOUT_S  default 120
"""
from __future__ import annotations

import json
import logging
import os
import re
import socket
import urllib.request
from ipaddress import ip_address
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


class LlmError(Exception):
    """Raised when the LLM endpoint fails or returns unusable output."""


_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_remote_allow_warned = False


def assert_llm_url_allowed(url: str) -> None:
    """Reject public LLM endpoints unless SAGE_LLM_ALLOW_REMOTE=1."""
    global _remote_allow_warned
    if os.environ.get("SAGE_LLM_ALLOW_REMOTE") == "1":
        if not _remote_allow_warned:
            logger.warning(
                "SAGE_LLM_ALLOW_REMOTE=1: consolidation may send episodic text to remote LLM endpoints"
            )
            _remote_allow_warned = True
        return
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise LlmError(f"unsupported LLM URL scheme: {parsed.scheme!r}")
    host = (parsed.hostname or "").lower()
    if host in _LOCAL_HOSTS:
        return
    try:
        addr = ip_address(host)
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, None)
            addr = ip_address(infos[0][4][0])
        except OSError as exc:
            raise LlmError(f"cannot resolve LLM host {host!r}") from exc
    if not (addr.is_private or addr.is_loopback or addr.is_link_local):
        raise LlmError(
            f"LLM URL {url!r} is not local/private; set SAGE_LLM_ALLOW_REMOTE=1 to override"
        )


def _post(payload: dict, url: str, timeout: float) -> str:
    """POST the chat payload and return choices[0].message.content.
    
    Wraps shape errors in LlmError; transport errors bubble to the caller
    which wraps them (single place decides retry semantics).
    """
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.load(resp)
    try:
        return data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LlmError(f"unexpected completion shape: {exc}") from exc


def chat_json(system: str, user: str, *, max_tokens: int = 2048) -> dict:
    """One chat completion whose reply must parse as a JSON object.

    Strips Markdown code fences (local models emit them constantly). Retries
    exactly once on a parse failure with a corrective nudge; the worker's
    cycle cadence is the outer retry loop — never loop here."""
    url = os.environ.get("SAGE_LLM_URL")
    model = os.environ.get("SAGE_LLM_MODEL")
    if not url or not model:
        raise LlmError("SAGE_LLM_URL and SAGE_LLM_MODEL must be set")
    assert_llm_url_allowed(url)
    timeout = float(os.environ.get("SAGE_LLM_TIMEOUT_S", "120"))

    def attempt(extra: str = "") -> dict:
        """One request+parse attempt; `extra` appends the corrective nudge on
        the retry pass.
        """
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user + extra},
            ],
            # extraction is transcription, not creation
            "temperature": 0.1,
            "max_tokens": max_tokens,
        }
        try:
            content = _post(payload, url, timeout)
        except LlmError:
            raise
        except Exception as exc:
            raise LlmError(f"LLM request failed: {exc}") from exc
        return json.loads(_FENCE_RE.sub("", content).strip())

    try:
        return attempt()
    except LlmError:
        raise
    except (json.JSONDecodeError, ValueError):
        logger.warning("LLM returned non-JSON; retrying once")
        try:
            return attempt("\n\nYour previous output was not valid JSON. Output only a JSON object.")
        except (json.JSONDecodeError, ValueError) as exc:
            raise LlmError(f"LLM output not JSON after retry: {exc}") from exc
