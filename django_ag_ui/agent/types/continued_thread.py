from __future__ import annotations

from dataclasses import dataclass, field

from django_ag_ui.agent.types.thread_prompt import ThreadPrompt


@dataclass(frozen=True)
class ContinuedThread:
    """The prompts of a thread a run continues: those before the run, and those it was sent."""

    before: list[ThreadPrompt]
    sent: list[ThreadPrompt]
    # Read before the run: once it starts, the list moves off the messages it goes on from.
    resumed: list[ThreadPrompt] = field(default_factory=list)


__all__ = ["ContinuedThread"]
