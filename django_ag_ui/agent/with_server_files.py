from __future__ import annotations

from collections.abc import Mapping, Sequence

from ag_ui.core import ActivityMessage, Message, ReasoningMessage, UserMessage
from django_spec_agents.contrib.store.types.stripped_file_activity_type import (
    STRIPPED_FILE_ACTIVITY_TYPE,
)
from pydantic_ai.ui.ag_ui._utils import FILE_ACTIVITY_TYPE, UPLOADED_FILE_ACTIVITY_TYPE

from django_ag_ui.agent.without_file_activities import without_file_activities
from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE

_FILES = (FILE_ACTIVITY_TYPE, UPLOADED_FILE_ACTIVITY_TYPE, STRIPPED_FILE_ACTIVITY_TYPE)


def with_server_files(posted: Sequence[Message], stored: Sequence[Message]) -> list[Message]:
    """``posted`` with no file activity of the client's, and ``stored``'s own in their places."""
    held = {message.id: message for message in stored if isinstance(message, ActivityMessage)}
    kept = [checked for message in posted for checked in _checked(message, held)]
    said = [
        message
        for message in kept
        if not isinstance(message, ActivityMessage) and message.subagent_run_id is None
    ]
    asked_again = bool(said) and isinstance(said[-1], UserMessage)
    ids = {message.id for message in kept}
    files: dict[str | None, list[Message]] = {}
    agreed = 0
    after: str | None = None
    for message in stored:
        if isinstance(message, ReasoningMessage) and message.id not in ids:
            continue
        if not isinstance(message, ActivityMessage):
            if agreed == len(said) or said[agreed].id != message.id:
                break
            agreed += 1
            after = message.id
        elif message.activity_type not in _FILES:
            after = message.id if message.id in ids else after
        elif agreed < len(said) or not asked_again:
            files.setdefault(after, []).append(message)
    out = files.pop(None, [])
    for message in kept:
        out += [message, *files.pop(message.id, [])]
    return out


def _checked(message: Message, held: Mapping[str, ActivityMessage]) -> list[Message]:
    """A posted message without files; a delivery that had some is the one the server stored."""
    kept = without_file_activities([message], _FILES)
    own = held.get(message.id)
    if message in kept or own is None or own.activity_type != ENQUEUED_MESSAGES_ACTIVITY_TYPE:
        return kept
    return [own]


__all__ = ["with_server_files"]
