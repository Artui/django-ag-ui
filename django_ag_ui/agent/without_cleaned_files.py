from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import replace
from typing import Any

from ag_ui.core import ActivityMessage, Message
from django_spec_agents.contrib.store.types.stripped_file_activity_type import (
    STRIPPED_FILE_ACTIVITY_TYPE as _CLEANED,
)
from pydantic_ai.messages import FilePart, ModelMessage, ModelResponse
from pydantic_ai.ui.ag_ui import AGUIAdapter
from pydantic_ai.ui.ag_ui._utils import FILE_ACTIVITY_TYPE

from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE

# What pydantic-ai 2.82 and later drop, in whole or part, from a file a client's history holds.
_LOST = ("id", "provider_details")


def without_cleaned_files(
    history: Sequence[ModelMessage], stored: Sequence[Message]
) -> list[ModelMessage]:
    """``history`` less each file ``stored`` has a cleaned record of, or may, its id being lost."""
    records = list(_records(stored))
    named = {_key(content): content for kind, content in records if kind == _CLEANED}
    if not named:
        return list(history)
    left = Counter(_key(content) for kind, content in records if kind == _CLEANED)
    held = {content.get("url") for kind, content in records if kind == FILE_ACTIVITY_TYPE}
    files = {
        (at, index): content
        for at, message in enumerate(history)
        if isinstance(message, ModelResponse)
        for index, part in enumerate(message.parts)
        if isinstance(part, FilePart) and (content := _dumped(message, part))["url"] not in held
    }
    gone: set[tuple[int, int]] = set()
    for place, content in files.items():
        if left[key := _key(content)]:
            left[key] -= 1
            gone.add(place)
    unmatched = [named[key] for key, count in left.items() if count]
    for place, content in files.items():
        if any(_may_be_of(record, content) for record in unmatched):
            gone.add(place)
    kept: list[ModelMessage] = []
    for at, message in enumerate(history):
        if not isinstance(message, ModelResponse):
            kept.append(message)
            continue
        parts = [part for index, part in enumerate(message.parts) if (at, index) not in gone]
        if len(parts) == len(message.parts):
            kept.append(message)
        elif parts:
            kept.append(replace(message, parts=parts))
    return kept


def _records(stored: Sequence[Message]) -> Iterator[tuple[str, Mapping[str, Any]]]:
    """The type and content of every stored activity, and of those an enqueued delivery holds."""
    for message in stored:
        if not isinstance(message, ActivityMessage):
            continue
        yield message.activity_type, message.content
        if message.activity_type == ENQUEUED_MESSAGES_ACTIVITY_TYPE:
            for entry in message.content.get("messages") or ():
                if isinstance(entry, dict) and isinstance(entry.get("content"), dict):
                    yield str(entry.get("activityType")), entry["content"]


def _dumped(message: ModelResponse, part: FilePart) -> dict[str, Any]:
    """The content of the activity ``part`` is stored as."""
    (activity,) = AGUIAdapter.dump_messages(
        [replace(message, parts=[part])], preserve_file_data=True
    )
    assert isinstance(activity, ActivityMessage)
    return activity.content


def _may_be_of(record: Mapping[str, Any], content: Mapping[str, Any]) -> bool:
    """Whether ``content`` is ``record``'s file less what a client-posted history loses."""
    if content.get("id") is not None or _key(content, *_LOST) != _key(record, *_LOST):
        return False
    kept, whole = content.get("provider_details"), record.get("provider_details")
    return not kept or (isinstance(whole, dict) and kept.items() <= whole.items())


def _key(content: Mapping[str, Any], *without: str) -> str:
    """What a file and its cleaned record share: every field but the bytes."""
    rest = {name: value for name, value in content.items() if name not in ("url", *without)}
    return json.dumps(rest, sort_keys=True, default=str)


__all__ = ["without_cleaned_files"]
