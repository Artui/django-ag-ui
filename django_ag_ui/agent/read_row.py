from __future__ import annotations

from ag_ui.core import Message
from django_spec_agents.persistence.types.conversation import Conversation

from django_ag_ui.constants import NAMED_BY_SERVER_FIELD
from django_ag_ui.persistence.named_messages import named_messages
from django_ag_ui.persistence.utils import messages_from_jsonable


def read_row(stored: Conversation) -> list[Message]:
    """The messages of ``stored``, one its host gave no id under the id a replay shows, marked."""
    named = named_messages(stored.messages, stored.thread_id)
    mark = {NAMED_BY_SERVER_FIELD: True}
    return messages_from_jsonable(
        [
            message
            if message is raw
            else {**message, "metadata": {**(message.get("metadata") or {}), **mark}}
            for message, raw in zip(named, stored.messages, strict=True)
        ]
    )


__all__ = ["read_row"]
