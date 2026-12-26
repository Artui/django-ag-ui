from __future__ import annotations

from collections.abc import Sequence

from ag_ui.core import ActivityMessage, Message, ReasoningMessage, UserMessage
from django_spec_agents.contrib.store.types.stripped_file_activity_type import (
    STRIPPED_FILE_ACTIVITY_TYPE,
)
from pydantic_ai.ui.ag_ui._utils import FILE_ACTIVITY_TYPE, UPLOADED_FILE_ACTIVITY_TYPE

# ``with_server_files`` has already chosen which of these ``posted`` holds.
_FILES = (FILE_ACTIVITY_TYPE, UPLOADED_FILE_ACTIVITY_TYPE, STRIPPED_FILE_ACTIVITY_TYPE)


def with_stored_activities(posted: Sequence[Message], stored: Sequence[Message]) -> list[Message]:
    """``posted`` with the stored activities it lacks, where its turns agree, thoughts aside."""
    files = {message.id for message in posted if _is_file(message)}
    if not stored or any(isinstance(m, ActivityMessage) and not _is_file(m) for m in posted):
        return list(posted)
    posted = [message for message in posted if not isinstance(message, ActivityMessage)]
    ids = {message.id for message in posted}
    stored = [m for m in stored if not (isinstance(m, ReasoningMessage) and m.id not in ids)]
    turns = [message for message in stored if not isinstance(message, ActivityMessage)]
    known = {message.id for message in stored}
    places = [
        at
        for at, message in enumerate(posted)
        if message.id in known or not isinstance(message, ReasoningMessage)
    ]
    agreed = 0
    while agreed < min(len(turns), len(places)) and turns[agreed].id == posted[places[agreed]].id:
        agreed += 1
    out: list[Message] = []
    seen = taken = 0
    for index, message in enumerate(stored):
        if not isinstance(message, ActivityMessage):
            if seen == agreed:
                break
            out += posted[taken : places[seen] + 1]
            taken = places[seen] + 1
            seen += 1
            continue
        if _is_file(message):
            out += [message] if message.id in files else []
            continue
        after = next((m for m in stored[index + 1 :] if not isinstance(m, ActivityMessage)), None)
        if after is None or seen < agreed or isinstance(after, UserMessage):
            out.append(message)
    return [*out, *posted[taken:]]


def _is_file(message: Message) -> bool:
    return isinstance(message, ActivityMessage) and message.activity_type in _FILES


__all__ = ["with_stored_activities"]
