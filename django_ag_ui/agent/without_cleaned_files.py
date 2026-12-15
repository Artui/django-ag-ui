from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import replace
from typing import Any

from ag_ui.core import ActivityMessage, Message
from django_spec_agents.contrib.store.types.stripped_file_activity_type import (
    STRIPPED_FILE_ACTIVITY_TYPE,
)
from pydantic_ai.messages import FilePart, ModelMessage, ModelResponse
from pydantic_ai.ui.ag_ui import AGUIAdapter
from pydantic_ai.ui.ag_ui._utils import FILE_ACTIVITY_TYPE

from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE


def without_cleaned_files(
    history: Sequence[ModelMessage], stored: Sequence[Message]
) -> list[ModelMessage]:
    """``history`` less each file the ``stored`` thread now holds only a cleaned record of."""
    records = list(_records(stored))
    cleaned = Counter(
        _key(content) for kind, content in records if kind == STRIPPED_FILE_ACTIVITY_TYPE
    )
    if not cleaned:
        return list(history)
    held = {content.get("url") for kind, content in records if kind == FILE_ACTIVITY_TYPE}
    kept: list[ModelMessage] = []
    for message in history:
        if not isinstance(message, ModelResponse):
            kept.append(message)
            continue
        parts = []
        for part in message.parts:
            if isinstance(part, FilePart):
                content = _dumped(message, part)
                key = _key(content)
                if cleaned[key] and content["url"] not in held:
                    cleaned[key] -= 1
                    continue
            parts.append(part)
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


def _key(content: Mapping[str, Any]) -> str:
    """What a file and its cleaned record share: every field but the bytes."""
    rest = {name: value for name, value in content.items() if name != "url"}
    return json.dumps(rest, sort_keys=True, default=str)


__all__ = ["without_cleaned_files"]
