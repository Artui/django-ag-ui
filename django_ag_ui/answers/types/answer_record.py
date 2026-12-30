from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AnswerRecord:
    """What a stored answer says about itself; ``None`` fields predate the record carrying them.

    ``completed`` is false for one stored while a partial could still be saved as an answer."""

    failed_tools: tuple[str, ...]
    generated_at: str | None
    run_id: str | None
    completed: bool = False


__all__ = ["AnswerRecord"]
