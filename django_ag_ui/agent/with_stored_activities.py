from __future__ import annotations

from collections.abc import Sequence

from ag_ui.core import ActivityMessage, Message, ReasoningMessage, UserMessage
from django_spec_agents.contrib.store.types.stripped_file_activity_type import (
    STRIPPED_FILE_ACTIVITY_TYPE,
)
from pydantic_ai.ui.ag_ui._utils import FILE_ACTIVITY_TYPE, UPLOADED_FILE_ACTIVITY_TYPE

from django_ag_ui.agent.agreed_ids import agreed_ids
from django_ag_ui.agent.in_shown_order import in_shown_order
from django_ag_ui.agent.unshown_ids import unshown_ids

# ``with_server_files`` has already chosen which of these ``posted`` holds.
_FILES = (FILE_ACTIVITY_TYPE, UPLOADED_FILE_ACTIVITY_TYPE, STRIPPED_FILE_ACTIVITY_TYPE)


def with_stored_activities(posted: Sequence[Message], stored: Sequence[Message]) -> list[Message]:
    """``posted`` with the activities and unshown messages of ``stored``, where the two agree."""
    if not stored:
        return list(posted)
    files = {message.id for message in posted if _is_file(message)}
    unshown = unshown_ids(stored, posted)
    if any(isinstance(m, ActivityMessage) and not _is_file(m) for m in posted):
        stored = [message for message in stored if not isinstance(message, ActivityMessage)]
    else:
        posted = [message for message in posted if not isinstance(message, ActivityMessage)]
    ids = {message.id for message in posted}
    stored = [m for m in stored if not (isinstance(m, ReasoningMessage) and m.id not in ids)]

    def lacked(message: Message) -> bool:
        return isinstance(message, ActivityMessage) or message.id in unshown

    told = [message for message in stored if not lacked(message)]
    shown = in_shown_order(told, posted)
    moved = {message.id for message in told} - {message.id for message in shown}
    stored = [message for message in stored if message.id not in moved]
    agreed = agreed_ids([message for message in posted if message.id not in moved], shown)
    first: list[Message] = []
    ahead: dict[str, list[Message]] = {message.id: [] for message in posted}
    behind: dict[str, list[Message]] = {message.id: [] for message in posted}
    before: Message | None = None
    for index, message in enumerate(stored):
        if not lacked(message):
            before = message
            continue
        after = next((m for m in stored[index + 1 :] if not lacked(m)), None)
        stays = after is None or after.id in agreed or isinstance(after, UserMessage)
        if not (message.id in files if _is_file(message) else stays):
            continue
        if before is not None and before.id in agreed:
            behind[before.id].append(message)
        elif after is not None and after.id in agreed and not (before and _asks(after)):
            ahead[after.id].append(message)
        elif before is None:
            first.append(message)
    placed = [one for m in posted for one in (*ahead[m.id], m, *behind[m.id])]
    return [*first, *placed]


def _asks(message: Message) -> bool:
    return isinstance(message, UserMessage)


def _is_file(message: Message) -> bool:
    return isinstance(message, ActivityMessage) and message.activity_type in _FILES


__all__ = ["with_stored_activities"]
