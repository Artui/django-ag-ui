from __future__ import annotations

from typing import TypeGuard

from pydantic_ai.messages import CompactionPart


def is_summary(part: object) -> TypeGuard[CompactionPart]:
    """Whether ``part`` may tell of older turns; a truncation only notes that some were left out."""
    return isinstance(part, CompactionPart) and getattr(part, "kind", "summary") != "truncation"


__all__ = ["is_summary"]
