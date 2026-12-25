from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from pydantic_ai import ModelRequestNode, RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import (
    EnqueuedMessagesEvent,
    ModelMessage,
    UserPromptPart,
)

from django_ag_ui.agent.enqueued_parts import enqueued_parts
from django_ag_ui.agent.types.delivery import Delivery


class MarkEnqueued(AbstractCapability[Any]):
    """Marks in metadata, for the step snapshots, what each ``enqueue`` call of a run delivered:
    its prompts' timestamps, or ``None`` where the whole message is the call's own.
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
        if isinstance(node, ModelRequestNode):
            self._mark_merged([*ctx.messages, node.request])
        return node

    async def on_event(self, ctx: RunContext[Any], *, event: Any) -> None:
        """Mark a delivery as it streams, which is before a snapshot that a resume starts from."""
        if not isinstance(event, EnqueuedMessagesEvent):
            return
        if not event.parts:
            mark = {Delivery.KEY: {event.enqueue_id: None}}
            for message in event.messages:
                message.metadata = {**(message.metadata or {}), **mark}
            return
        for message in ctx.messages:
            if _holds(message, event.parts[0]):
                _add(message, event.enqueue_id, event.parts)

    def _mark_merged(self, messages: Sequence[ModelMessage]) -> None:
        resumed, self._resumed = self._resumed, []
        for message in messages:
            if Delivery.KEY not in (message.metadata or {}):
                for part, name in resumed:
                    if _holds(message, part):
                        _add(message, name, [part])


def _holds(message: ModelMessage, wanted: object) -> bool:
    return any(part is wanted for part in message.parts)


def _add(message: ModelMessage, enqueue_id: str, parts: Sequence[Any]) -> None:
    """Name the prompts among ``parts`` in the mark, in place: the run holds on to the object."""
    metadata = message.metadata or {}
    mark = dict(metadata.get(Delivery.KEY) or {})
    told = [part.timestamp.isoformat() for part in parts if isinstance(part, UserPromptPart)]
    mark[enqueue_id] = [*mark.get(enqueue_id, []), *told]
    message.metadata = {**metadata, Delivery.KEY: mark}


__all__ = ["MarkEnqueued"]
