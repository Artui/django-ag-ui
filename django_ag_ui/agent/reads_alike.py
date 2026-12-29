from __future__ import annotations

from ag_ui.core import Message, UserMessage

from django_ag_ui.agent.types.thread_prompt import ThreadPrompt


def reads_alike(message: Message, other: Message) -> bool:
    """Whether two copies of one message say and show the same, which only a prompt may not."""
    if not isinstance(message, UserMessage) or not isinstance(other, UserMessage):
        return True
    return all(ThreadPrompt.of(message).likeness(other))


__all__ = ["reads_alike"]
