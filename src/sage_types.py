"""Shared domain types aligned with schema CHECK constraints."""
from __future__ import annotations

from enum import Enum


class FactType(str, Enum):
    """Matches schema/03_semantic.sql facts.fact_type CHECK."""

    AGENT_MEMORY = "agent_memory"
    USER_PROFILE = "user_profile"
    EVIDENCE = "evidence"
    CONCEPT = "concept"
    DOCUMENT = "document"
