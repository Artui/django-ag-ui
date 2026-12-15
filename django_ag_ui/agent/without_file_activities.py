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
    content = _kept_content({message.activity_type}, message.content, types)
    if content is None or content is message.content:
        return None if content is None else message
    return message.model_copy(update={"content": content})


def _kept_content(kinds: set[Any], content: Any, types: Sequence[str]) -> Any:
    """An activity's ``content`` without files, however deep, or ``None`` to drop the activity."""
    if not kinds.isdisjoint(types):
        return None
    entries = content.get("messages") if isinstance(content, dict) else None
    if ENQUEUED_MESSAGES_ACTIVITY_TYPE not in kinds or not isinstance(entries, list):
        return content
    left = [kept for entry in entries if (kept := _kept_entry(entry, types)) is not None]
    if len(left) == len(entries) and all(a is b for a, b in zip(left, entries, strict=True)):
        return content
    return {**content, "messages": left} if left else None


def _kept_entry(entry: Any, types: Sequence[str]) -> Any:
    """A delivered entry, as JSON, without the files in it, or ``None`` when nothing is left."""
    if not isinstance(entry, dict):
        return entry
    kinds = {kind for key in _TYPE_KEYS if isinstance(kind := entry.get(key), str)}
    held = entry.get("content")
    content = _kept_content(kinds, held, types)
    if content is held:
        return entry
    return None if content is None else {**entry, "content": content}


__all__ = ["without_file_activities"]
