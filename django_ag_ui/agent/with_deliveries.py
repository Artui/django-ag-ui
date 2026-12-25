from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ag_ui.core import ActivityMessage, Message

from django_ag_ui.agent.types.delivery import Delivery
from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE


def with_deliveries(messages: Sequence[Message]) -> list[Message]:
    """``messages``, those a tool enqueued in the activity their run would have stored them as."""
    held = {message.id for message in messages if _delivery(message) is None}
    entries: dict[str, list[dict[str, Any]]] = {}
    for message in messages:
        if (delivery := _delivery(message)) is not None and delivery.enqueue_id not in held:
            entries.setdefault(delivery.enqueue_id, []).append(_entry(message))
    out: list[Message] = []
    for message in messages:
        delivery = _delivery(message)
        if delivery is None:
            out.append(message)
        elif (told := entries.pop(delivery.enqueue_id, None)) is not None:
            out.append(_activity(delivery.enqueue_id, told))
    return out


def _activity(enqueue_id: str, told: list[dict[str, Any]]) -> ActivityMessage:
    return ActivityMessage(
        id=enqueue_id,
        role="activity",
        activity_type=ENQUEUED_MESSAGES_ACTIVITY_TYPE,
        content={"messages": told},
    )


def _delivery(message: Message) -> Delivery | None:
    mark = (message.metadata or {}).get(Delivery.KEY)
    return mark if isinstance(mark, Delivery) else None


def _entry(message: Message) -> dict[str, Any]:
    metadata = {k: v for k, v in (message.metadata or {}).items() if k != Delivery.KEY}
    bare = message.model_copy(update={"metadata": metadata or None})
    return bare.model_dump(mode="json", by_alias=True, exclude_none=True)


__all__ = ["with_deliveries"]
