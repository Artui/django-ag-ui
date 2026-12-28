from __future__ import annotations

from dataclasses import dataclass, field

from ag_ui.core import UserMessage

from django_ag_ui.agent.types.thread_prompt import ThreadPrompt


@dataclass(frozen=True)
class UnsavedRun:
    """A run its thread's row holds nothing of, and the prompts the client posted to it."""

    run_id: str
    prompts: tuple[UserMessage, ...]
    answers: bool = field(default=False, kw_only=True)
    """Whether the client also answered a call that waited for it."""
    sent: tuple[ThreadPrompt, ...] = field(default=(), kw_only=True)
    """Those of ``prompts`` the run's compacted snapshot lists as its turn, with their files."""


__all__ = ["UnsavedRun"]
