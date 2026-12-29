from __future__ import annotations

from collections.abc import Sequence
from itertools import takewhile

from ag_ui.core import ActivityMessage, Message

from django_ag_ui.agent.message_key import message_key
from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE


def with_settled_notes(messages: Sequence[Message], thread: Sequence[Message]) -> list[Message]:
    """``messages`` with each note of ``thread`` they lack, after the message it followed there."""
    out = [*messages]
    held = {message.id for message in messages}
    last: Message | None = None
    for message in thread:
        if not isinstance(message, ActivityMessage):
            last = message
        elif message.activity_type == ENQUEUED_MESSAGES_ACTIVITY_TYPE and message.id not in held:
            keys = [last and message_key(one) == message_key(last) for one in out]
            if any(keys):
                at = len(keys) - keys[::-1].index(True)
                at += len([*takewhile(lambda one: isinstance(one, ActivityMessage), out[at:])])
                out.insert(at, message)
    return out


__all__ = ["with_settled_notes"]
