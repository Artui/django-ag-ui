from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ag_ui.core import ActivityMessage, Message

from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE

_TEXT_PART = "text"
_INLINE_SOURCE = "data"


def strip_binary_content(messages: Sequence[Message]) -> list[Message]:
    """Copies of ``messages`` with inlined file bytes removed."""
    kept: list[Message] = []
    for message in messages:
        if isinstance(message, ActivityMessage):
            held = _without_inline_files(message)
            if held is not None:
                kept.append(held)
            continue
        content = message.content
        if not isinstance(content, list):
            kept.append(message)
            continue
        parts = [part for part in content if not _is_inline_binary(part)]
        if not parts:
            continue
        if len(parts) == len(content):
            kept.append(message)
            continue
        kept.append(message.model_copy(update={"content": parts}))
    return kept


def _is_inline_binary(part: Any) -> bool:
    """Whether ``part`` carries bytes inline rather than a reference to them."""
    if part.type == _TEXT_PART:
        return False
    return part.source.type == _INLINE_SOURCE


def _without_inline_files(activity: ActivityMessage) -> ActivityMessage | None:
    """``activity`` less the inline files of the messages an enqueue delivered, or ``None``."""
    entries = activity.content.get("messages")
    if activity.activity_type != ENQUEUED_MESSAGES_ACTIVITY_TYPE or not isinstance(entries, list):
        return activity
    kept = [entry for entry in map(_entry_without_inline_files, entries) if entry is not None]
    if kept == entries:
        return activity
    if not kept:
        return None
    return activity.model_copy(update={"content": {**activity.content, "messages": kept}})


def _entry_without_inline_files(entry: Any) -> Any:
    """A delivered message less its inline files, or ``None`` when only they were in it."""
    parts = entry.get("content") if isinstance(entry, dict) else None
    if not isinstance(parts, list):
        return entry
    left = [part for part in parts if not _is_inline_part(part)]
    if not left:
        return None
    return entry if len(left) == len(parts) else {**entry, "content": left}


def _is_inline_part(part: Any) -> bool:
    """Whether a part of a stored delivery is a dict whose source holds bytes inline."""
    source = part.get("source") if isinstance(part, dict) else None
    return isinstance(source, dict) and source.get("type") == _INLINE_SOURCE


__all__ = ["strip_binary_content"]
