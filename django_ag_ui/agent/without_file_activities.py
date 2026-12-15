from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ag_ui.core import ActivityMessage, Message

from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE

# The wire key and the Python one, since pydantic-ai loads a nested message under either.
_TYPE_KEYS = ("activityType", "activity_type")


def without_file_activities(messages: Sequence[Message], types: Sequence[str]) -> list[Message]:
    """``messages`` less the activities of ``types``, and those inside an enqueued delivery."""
    kept = [_kept(message, types) for message in messages]
    return [message for message in kept if message is not None]


def _kept(message: Message, types: Sequence[str]) -> Message | None:
    """``message``, its delivery without the files in it, or ``None`` when nothing is left."""
    if not isinstance(message, ActivityMessage):
        return message
    if message.activity_type in types:
        return None
    entries = message.content.get("messages")
    if message.activity_type != ENQUEUED_MESSAGES_ACTIVITY_TYPE or not isinstance(entries, list):
        return message
    left = [entry for entry in entries if not _is_one_of(entry, types)]
    if len(left) == len(entries):
        return message
    if not left:
        return None
    return message.model_copy(update={"content": {**message.content, "messages": left}})


def _is_one_of(entry: Any, types: Sequence[str]) -> bool:
    """Whether a delivered entry, as JSON, is an activity of one of ``types``."""
    return isinstance(entry, dict) and any(entry.get(key) in types for key in _TYPE_KEYS)


__all__ = ["without_file_activities"]
