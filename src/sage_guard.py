"""Shared PII guard for server, ingest, and migrate paths."""
from __future__ import annotations

import os

from pii_guard import PiiPolicy, apply_policy

DEFAULT_POLICY = PiiPolicy(os.getenv("SAGE_PII_POLICY", "reject").lower())


def guard_text(
    text: str | None,
    *,
    field: str = "text",
    policy: PiiPolicy | None = None,
) -> str | None:
    """Apply PII policy. Raises ValueError on reject."""
    if text is None:
        return None
    pol = policy or DEFAULT_POLICY
    if pol == PiiPolicy.OFF:
        return text
    cleaned, _kinds = apply_policy(text, pol)
    return cleaned


def guard_texts(values: dict[str, str | None], policy: PiiPolicy | None = None) -> dict[str, str | None]:
    """Guard multiple named text fields."""
    return {key: guard_text(val, field=key, policy=policy) for key, val in values.items()}
