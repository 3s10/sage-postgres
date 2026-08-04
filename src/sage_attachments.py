"""Attachment payload scanning — PII/secrets on bounded sample (R9).

Scan cap is documented in OPERATIONS.md; only the first ATTACHMENT_SCAN_BYTES
of text-like payloads are checked (accepted ceiling for v2).
"""
from __future__ import annotations

from pii_guard import PiiPolicy

from sage_guard import DEFAULT_POLICY, PiiRejectionError, guard_text

ATTACHMENT_SCAN_BYTES = 65536

_BLOCKED_ATTACHMENT_TYPES = frozenset({
    "application/x-msdownload",
    "application/x-executable",
    "application/vnd.microsoft.portable-executable",
})


def scan_attachment(
    data: bytes | bytearray | memoryview,
    *,
    field: str = "attachment",
    content_type: str,
    policy: PiiPolicy | None = None,
) -> None:
    """Scan attachment payload for PII/secrets. Raises PiiRejectionError on reject."""
    if content_type.lower() in _BLOCKED_ATTACHMENT_TYPES:
        raise PiiRejectionError(f"blocked attachment content type: {content_type}")

    pol = policy or DEFAULT_POLICY
    if pol == PiiPolicy.OFF:
        return

    raw = bytes(data)
    head = raw[:4096].decode("latin-1", errors="ignore")
    if "BEGIN PRIVATE KEY" in head or "BEGIN RSA PRIVATE KEY" in head:
        raise PiiRejectionError(f"blocked secret pattern in {field}")

    scannable = content_type.lower().startswith("text/") or content_type.lower() in (
        "application/json",
        "application/xml",
    )
    if scannable:
        sample = raw[:ATTACHMENT_SCAN_BYTES].decode("utf-8", errors="replace")
        guard_text(sample, field=field, policy=pol)
    elif "ghp_" in head or "sk-" in head:
        raise PiiRejectionError(f"blocked secret pattern in {field}")
