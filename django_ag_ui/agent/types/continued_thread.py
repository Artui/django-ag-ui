from __future__ import annotations

from dataclasses import dataclass

from django_ag_ui.agent.types.thread_prompt import ThreadPrompt


@dataclass(frozen=True)
class ContinuedThread:
    """The prompts of a thread a run continues: those before the run, and those it was sent."""

    before: list[ThreadPrompt]
    sent: list[ThreadPrompt]


__all__ = ["ContinuedThread"]
