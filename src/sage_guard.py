"""Shared PII guard for server, ingest, and migrate paths."""
from __future__ import annotations

import os

from pii_guard import PiiPolicy, apply_policy

_VALID_PII_POLICIES = frozenset(p.value for p in PiiPolicy)
_raw = os.getenv("SAGE_PII_POLICY", "reject").lower()
if _raw not in _VALID_PII_POLICIES:
    raise SystemExit(
        f"Invalid SAGE_PII_POLICY={_raw!r}; must be one of: {', '.join(sorted(_VALID_PII_POLICIES))}"
    )
DEFAULT_POLICY = PiiPolicy(_raw)


class PiiRejectionError(ValueError):
    """Raised when PII policy blocks content."""


def guard_text(
    text: str | None,
    *,
    field: str = "text",
    policy: PiiPolicy | None = None,
) -> str | None:
    """Apply PII policy. Raises PiiRejectionError on reject."""
    if text is None:
        return None
    pol = policy or DEFAULT_POLICY
    if pol == PiiPolicy.OFF:
        return text
    try:
        cleaned, kinds = apply_policy(text, pol)
    except ValueError as exc:
        raise PiiRejectionError(str(exc)) from exc
    if kinds and pol != PiiPolicy.REDACT:
        raise PiiRejectionError(f"PII detected in {field}: {', '.join(kinds)}")
    return cleaned


def guard_texts(values: dict[str, str | None], policy: PiiPolicy | None = None) -> dict[str, str | None]:
    """Guard multiple named text fields."""
    return {key: guard_text(val, field=key, policy=policy) for key, val in values.items()}


def guard_json(
    value: object,
    *,
    field: str = "metadata",
    policy: PiiPolicy | None = None,
) -> object:
    """Recursively apply PII policy to string leaves in JSON-like structures."""
    if value is None:
        return None
    if isinstance(value, str):
        return guard_text(value, field=field, policy=policy)
    if isinstance(value, dict):
        return {k: guard_json(v, field=f"{field}.{k}", policy=policy) for k, v in value.items()}
    if isinstance(value, list):
        return [guard_json(item, field=f"{field}[{i}]", policy=policy) for i, item in enumerate(value)]
    return value
