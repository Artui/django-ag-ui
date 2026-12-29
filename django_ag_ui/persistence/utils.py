from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ag_ui.core import ActivityMessage, Message
from pydantic import TypeAdapter

from django_ag_ui.agent.guides_offered import GUIDES_OFFERED_EVENT_NAME

# In the transport, not the substrate: a ``Conversation``'s messages are JSON
# records whose shape the transport owns, so the AG-UI wire type is converted at
# the edge that speaks it and the store round-trips the result verbatim.
_MESSAGES = TypeAdapter(list[Message])


def messages_to_jsonable(messages: list[Message]) -> list[dict[str, Any]]:
    """Serialise AG-UI messages to JSON-safe dicts for storage."""
    return _MESSAGES.dump_python(messages, mode="json", by_alias=True, exclude_none=True)


def messages_from_jsonable(raw: Any) -> list[Message]:
    """Rebuild AG-UI messages from stored JSON-safe dicts."""
    return _MESSAGES.validate_python(raw)


def last_message(messages: Sequence[Message]) -> Message | None:
    """The last of ``messages``, less the guides-offered record, whose id never changes."""
    for message in reversed(messages):
        if not (
            isinstance(message, ActivityMessage)
            and message.activity_type == GUIDES_OFFERED_EVENT_NAME
        ):
            return message
    return None


def stored_messages_to_wire(raw: Any) -> list[dict[str, Any]]:
    """Re-serialise stored message records into the AG-UI wire shape."""
    return messages_to_jsonable(messages_from_jsonable(raw))


__all__ = [
    "last_message",
    "messages_from_jsonable",
    "messages_to_jsonable",
    "stored_messages_to_wire",
]
