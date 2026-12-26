from __future__ import annotations

from dataclasses import dataclass, field

from ag_ui.core import UserMessage


@dataclass(frozen=True)
class UnsavedRun:
    """A run its thread's row holds nothing of, and the prompts the client posted to it."""

    run_id: str
    prompts: tuple[UserMessage, ...]
    answers: bool = field(default=False, kw_only=True)
    """Whether the client also answered a call that waited for it."""


__all__ = ["UnsavedRun"]
