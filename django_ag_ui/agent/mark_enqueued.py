from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from typing import Any

from pydantic_ai import ModelRequestNode, RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import EnqueuedMessagesEvent, ModelMessage

from django_ag_ui.agent.enqueued_parts import enqueued_parts
from django_ag_ui.agent.types.delivery import Delivery


class MarkEnqueued(AbstractCapability[Any]):
    """Marks in metadata, for the step snapshots, what each ``enqueue`` call of a run delivered:
    what tells its parts apart, or ``None`` where the whole message is the call's own.
    """

    def __init__(self, history: Sequence[ModelMessage] = ()) -> None:
        # A resume that merges two requests drops their metadata and keeps their parts.
        self._resumed = [
            (part, name)
            for message in history
            for name, parts in enqueued_parts(message)
            if name is not None
            for part in parts
        ]

    async def before_node_run(self, ctx: RunContext[Any], *, node: Any) -> Any:
        # Every node: a resume can run its calls and pause again before any model request.
        request = [node.request] if isinstance(node, ModelRequestNode) else []
        self._mark_merged([*ctx.messages, *request])
        return node

    async def on_event(self, ctx: RunContext[Any], *, event: Any) -> None:
        if not isinstance(event, EnqueuedMessagesEvent):
            return
        mark = {Delivery.KEY: {event.enqueue_id: None}}
        for message in event.messages:
            message.metadata = {**(message.metadata or {}), **mark}
        held = set(map(id, ctx.messages))
        # The rest by what tells their parts: in the request being sent, or a compaction's copy.
        moved = [message for message in event.messages if id(message) not in held]
        wanted = Counter(Delivery.told(part) for message in moved for part in message.parts)
        del wanted[None]
        for message in ctx.messages:
            if taken := wanted & _unnamed(message):
                _add(message, event.enqueue_id, list(taken.elements()))
                wanted -= taken

    def _mark_merged(self, messages: Sequence[ModelMessage]) -> None:
        for message in messages:
            if Delivery.KEY not in (message.metadata or {}):
                for part, name in self._resumed:
                    if any(held is part for held in message.parts):
                        _add(message, name, [Delivery.told(part)])


def _unnamed(message: ModelMessage) -> Counter[str | None]:
    """The parts of ``message`` that its mark gives to no ``enqueue`` call yet."""
    mark = (message.metadata or {}).get(Delivery.KEY) or {}
    if None in mark.values():
        return Counter()
    named = Counter(one for told in mark.values() for one in told)
    return Counter(map(Delivery.told, message.parts)) - named


def _add(message: ModelMessage, enqueue_id: str, told: Sequence[str | None]) -> None:
    """Name ``told`` in the mark, in place: the run holds on to the object."""
    metadata = message.metadata or {}
    mark = dict(metadata.get(Delivery.KEY) or {})
    mark[enqueue_id] = [*mark.get(enqueue_id, []), *told]
    message.metadata = {**metadata, Delivery.KEY: mark}


__all__ = ["MarkEnqueued"]
