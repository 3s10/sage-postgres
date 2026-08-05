"""Shared Pydantic field validators for request models."""
from __future__ import annotations

import json
import math

from sage_config import MAX_METADATA_SIZE


def bound_metadata(v: dict) -> dict:
    """Reject metadata larger than MAX_METADATA_SIZE when JSON-serialized."""
    if len(json.dumps(v)) > MAX_METADATA_SIZE:
        raise ValueError(f"metadata must be <= {MAX_METADATA_SIZE} bytes")
    return v


def finite_embedding(v: list[float] | None) -> list[float] | None:
    """Reject NaN/Inf embedding components (cosine distance undefined)."""
    if v is not None and not all(math.isfinite(x) for x in v):
        raise ValueError("embedding must not contain NaN or Inf")
    return v
