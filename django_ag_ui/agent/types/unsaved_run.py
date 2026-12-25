from __future__ import annotations

from dataclasses import dataclass

from ag_ui.core import UserMessage


@dataclass(frozen=True)
class UnsavedRun:
    """A run its thread's row holds nothing of, and the prompts the client posted to it."""

    run_id: str
    prompts: tuple[UserMessage, ...]


__all__ = ["UnsavedRun"]
