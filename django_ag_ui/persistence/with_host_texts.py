from __future__ import annotations

from collections.abc import Sequence

from ag_ui.core import Message, UserMessage

from django_ag_ui.persistence.message_digest import message_digest
from django_ag_ui.persistence.types.host_change import HostChange


def with_host_texts(
    thread: Sequence[Message], changes: Sequence[HostChange], row: Sequence[Message]
) -> list[Message]:
    """An answer read from the model's history has another id: its turn and its text name it."""
    held = {message.id: message for message in row}
    ids = {message.id for message in thread}
    named = {change.id: change for change in changes}
    lost = [change for change in changes if change.id not in ids]
    out: list[Message | None] = []
    turn = None
    for message in thread:
        if isinstance(message, UserMessage):
            turn = message.id
        said = message_digest(message)
        change = named.get(message.id) or next(
            (
                one
                for one in lost
                if one.after == turn and said in one.was and message.id not in held
            ),
            None,
        )
        if change is None or said not in change.was:
            out.append(message)
            continue
        lost = [one for one in lost if one is not change]
        out.append(held.get(change.id))
    return [message for message in out if message is not None]


__all__ = ["with_host_texts"]
