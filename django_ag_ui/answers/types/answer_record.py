from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AnswerRecord:
    """What a stored answer says about itself; ``None`` fields predate the record carrying them."""

    failed_tools: tuple[str, ...]
    generated_at: str | None
    run_id: str | None


__all__ = ["AnswerRecord"]
