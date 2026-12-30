from __future__ import annotations

from collections.abc import Sequence
from itertools import takewhile

from ag_ui.core import ActivityMessage, Message, ReasoningMessage, UserMessage
from django_spec_agents.contrib.store.types.stripped_file_activity_type import (
    STRIPPED_FILE_ACTIVITY_TYPE,
)
from pydantic_ai.ui.ag_ui._utils import FILE_ACTIVITY_TYPE, UPLOADED_FILE_ACTIVITY_TYPE

# ``with_server_files`` has already chosen which of these ``posted`` holds.
_FILES = (FILE_ACTIVITY_TYPE, UPLOADED_FILE_ACTIVITY_TYPE, STRIPPED_FILE_ACTIVITY_TYPE)


def with_stored_activities(posted: Sequence[Message], stored: Sequence[Message]) -> list[Message]:
    """``posted`` with the stored activities it lacks, where its answers agree with them."""
    files = {message.id for message in posted if _is_file(message)}
    if not stored or any(isinstance(m, ActivityMessage) and not _is_file(m) for m in posted):
        return list(posted)
    posted = [message for message in posted if not isinstance(message, ActivityMessage)]
    ids = {message.id for message in posted}
    stored = [m for m in stored if not (isinstance(m, ReasoningMessage) and m.id not in ids)]
    agreed = _agreed(posted, [m for m in stored if not isinstance(m, ActivityMessage)])
    first: list[Message] = []
    ahead: dict[str, list[Message]] = {message.id: [] for message in posted}
    behind: dict[str, list[Message]] = {message.id: [] for message in posted}
    before: Message | None = None
    for index, message in enumerate(stored):
        if not isinstance(message, ActivityMessage):
            before = message
            continue
        after = next((m for m in stored[index + 1 :] if not isinstance(m, ActivityMessage)), None)
        stays = after is None or after.id in agreed or isinstance(after, UserMessage)
        if not (message.id in files if _is_file(message) else stays):
            continue
        if before is None:
            first.append(message)
        elif before.id in agreed:
            behind[before.id].append(message)
        elif after is not None and after.id in agreed:
            ahead[after.id].append(message)
    placed = [one for m in posted for one in (*ahead[m.id], m, *behind[m.id])]
    return [*first, *placed]


def _agreed(posted: Sequence[Message], stored: Sequence[Message]) -> set[str]:
    """The ids both open with, past the prompts and thoughts that only one of them has."""
    skipped = (ReasoningMessage, UserMessage)
    one, other = {message.id for message in posted}, {message.id for message in stored}
    ours = [m.id for m in posted if m.id in other or not isinstance(m, skipped)]
    theirs = [m.id for m in stored if m.id in one or not isinstance(m, UserMessage)]
    same = takewhile(lambda pair: pair[0] == pair[1], zip(ours, theirs, strict=False))
    return {name for name, _ in same}


def _is_file(message: Message) -> bool:
    return isinstance(message, ActivityMessage) and message.activity_type in _FILES


__all__ = ["with_stored_activities"]
