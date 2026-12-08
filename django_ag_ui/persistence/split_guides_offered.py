from __future__ import annotations

from collections.abc import Sequence

from ag_ui.core import ActivityMessage, Message

from django_ag_ui.agent.guides_offered import GUIDES_OFFERED_EVENT_NAME


def split_guides_offered(messages: Sequence[Message]) -> tuple[list[Message], list[str]]:
    """``messages`` without their guides-offered records, and those records' names, first seen."""
    kept: list[Message] = []
    names: list[str] = []
    for message in messages:
        if not _is_record(message):
            kept.append(message)
            continue
        content = message.content if isinstance(message.content, dict) else {}
        found = content.get("names")
        for name in found if isinstance(found, list) else []:
            if isinstance(name, str) and name not in names:
                names.append(name)
    return kept, names


def _is_record(message: Message) -> bool:
    return (
        isinstance(message, ActivityMessage) and message.activity_type == GUIDES_OFFERED_EVENT_NAME
    )
