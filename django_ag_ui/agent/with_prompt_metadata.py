from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ag_ui.core import Message, UserMessage
from pydantic_ai.messages import ModelMessage

from django_ag_ui.agent.utils import prompt_marks


def with_prompt_metadata(messages: Sequence[ModelMessage], dumped: list[Message]) -> list[Message]:
    """``dumped``, each user message carrying its prompt part's metadata, which upstream drops."""
    marks = prompt_marks(messages)
    users = [message for message in dumped if isinstance(message, UserMessage)]
    if len(users) != len(marks) or not any(marks):
        return dumped
    by_id = {id(user): mark for user, mark in zip(users, marks, strict=True)}
    return [_stamped(message, by_id.get(id(message))) for message in dumped]


def _stamped(message: Message, mark: dict[str, Any] | None) -> Message:
    if mark is None:
        return message
    return message.model_copy(update={"metadata": {**(message.metadata or {}), **mark}})


__all__ = ["with_prompt_metadata"]
