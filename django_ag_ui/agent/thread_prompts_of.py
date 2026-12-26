from __future__ import annotations

from collections.abc import Sequence

from pydantic_ai.messages import ModelMessage

from django_ag_ui.agent.types.thread_prompt import ThreadPrompt


def thread_prompts_of(history: Sequence[ModelMessage]) -> list[ThreadPrompt] | None:
    """The prompts of the thread ``history`` was saved for, or ``None`` before they were listed."""
    for message in reversed(history):
        if (listed := (message.metadata or {}).get(ThreadPrompt.KEY)) is not None:
            return [ThreadPrompt(**one) for one in listed]
    return None


__all__ = ["thread_prompts_of"]
