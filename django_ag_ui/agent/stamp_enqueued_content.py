from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from pydantic_ai.messages import ModelMessage

from django_ag_ui.agent.utils import prompt_marks


def stamp_enqueued_content(
    messages: Sequence[ModelMessage], content: dict[str, Any]
) -> dict[str, Any]:
    """An enqueued-messages activity's ``content``, each user entry carrying its part's metadata."""
    marks = prompt_marks(messages)
    entries = content.get("messages") or []
    users = [entry for entry in entries if entry.get("role") == "user"]
    if len(users) != len(marks) or not any(marks):
        return content
    by_id = {id(user): mark for user, mark in zip(users, marks, strict=True)}
    return {
        **content,
        "messages": [_stamped_entry(entry, by_id.get(id(entry))) for entry in entries],
    }


def _stamped_entry(entry: dict[str, Any], mark: dict[str, Any] | None) -> dict[str, Any]:
    if mark is None:
        return entry
    return {**entry, "metadata": {**(entry.get("metadata") or {}), **mark}}


__all__ = ["stamp_enqueued_content"]
