from __future__ import annotations

from collections.abc import Sequence

from ag_ui.core import AssistantMessage, Message, UserMessage

from django_ag_ui.agent.types.thread_prompt import ThreadPrompt


def reads_the_same(one: Sequence[Message], other: Sequence[Message]) -> bool:
    """Whether both hold the same prompts and the same answers, whatever the steps between."""
    return _said(one) == _said(other)


def _said(messages: Sequence[Message]) -> list[object]:
    return [
        (ThreadPrompt.of(message), message.metadata)
        if isinstance(message, UserMessage)
        else message.content
        for message in messages
        if isinstance(message, UserMessage)
        or (isinstance(message, AssistantMessage) and message.content)
    ]


__all__ = ["reads_the_same"]
