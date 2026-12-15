from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import aclosing
from typing import Any, cast

from ag_ui.core import (
    BaseEvent,
    ReasoningMessageChunkEvent,
    ReasoningMessageStartEvent,
    ReasoningStartEvent,
    TextMessageChunkEvent,
    TextMessageStartEvent,
)
from pydantic_ai.messages import CustomEvent, FunctionToolResultEvent, OutputToolResultEvent

from django_ag_ui.constants import SENT_BY_TOOL_FIELD

# The native events whose AG-UI payload pydantic-ai streams verbatim; none starts a model's message.
_CARRIERS = (FunctionToolResultEvent, OutputToolResultEvent, CustomEvent)
_OPENERS = (
    TextMessageStartEvent,
    TextMessageChunkEvent,
    ReasoningStartEvent,
    ReasoningMessageStartEvent,
    ReasoningMessageChunkEvent,
)


class ToolMessageMarker:
    """Marks each message a host tool streams itself, told by the native event it came out of.

    The transform pulls one native event at a time, so what it yields until the next is that one's.
    """

    def __init__(self) -> None:
        self._carried = False

    async def watch(self, native: AsyncIterator[Any]) -> AsyncIterator[Any]:
        """Pass the ``native`` events through, noting whether each can carry a tool's message."""
        async with aclosing(cast("Any", native)) as opened:
            async for event in opened:
                self._carried = isinstance(event, _CARRIERS)
                yield event

    async def mark(self, events: AsyncIterator[BaseEvent]) -> AsyncIterator[BaseEvent]:
        """The transformed ``events``, each message a tool opened marked beside its own metadata."""
        async for event in events:
            if self._carried and isinstance(event, _OPENERS):
                metadata = {**(event.metadata or {}), SENT_BY_TOOL_FIELD: True}
                event = event.model_copy(update={"metadata": metadata})
            yield event


__all__ = ["ToolMessageMarker"]
