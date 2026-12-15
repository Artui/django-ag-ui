from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import pytest
from ag_ui.core import (
    BaseEvent,
    ReasoningMessageChunkEvent,
    ReasoningMessageStartEvent,
    ReasoningStartEvent,
    TextMessageChunkEvent,
    TextMessageContentEvent,
    TextMessageStartEvent,
)
from pydantic_ai.messages import (
    CustomEvent,
    FunctionToolResultEvent,
    OutputToolResultEvent,
    PartStartEvent,
    TextPart,
    ToolReturnPart,
)

from django_ag_ui.agent.tool_message_marker import ToolMessageMarker
from django_ag_ui.constants import SENT_BY_TOOL_FIELD

_RESULT = ToolReturnPart(tool_name="t", content="ok", tool_call_id="c")


@dataclass
class _Emitted(CustomEvent, name="marker_test_emitted"):
    """An event a tool emits while it runs."""


class _Native:
    """The native stream, with whether it was closed."""

    def __init__(self, *events: Any) -> None:
        self.closed = False
        self._events = iter(events)

    def __aiter__(self) -> _Native:
        return self

    async def __anext__(self) -> Any:
        try:
            return next(self._events)
        except StopIteration:
            raise StopAsyncIteration from None

    async def aclose(self) -> None:
        self.closed = True


async def _marked(native: Any, event: BaseEvent) -> list[bool]:
    marker = ToolMessageMarker()

    async def transform(events: AsyncIterator[Any]) -> AsyncIterator[BaseEvent]:
        async for _ in events:
            yield event

    out = [e async for e in marker.mark(transform(marker.watch(native)))]
    return [(e.metadata or {}).get(SENT_BY_TOOL_FIELD) is True for e in out]


@pytest.mark.parametrize(
    "carrier",
    [FunctionToolResultEvent(_RESULT), OutputToolResultEvent(_RESULT), _Emitted()],
    ids=["function", "output", "custom"],
)
async def test_a_message_out_of_a_tools_event_is_marked_and_the_models_next_is_not(
    carrier: Any,
) -> None:
    native = _Native(carrier, PartStartEvent(index=0, part=TextPart("hi")))

    assert await _marked(native, TextMessageStartEvent(message_id="m")) == [True, False]
    assert native.closed


@pytest.mark.parametrize(
    ("event", "marked"),
    [
        (TextMessageChunkEvent(message_id="m", delta="x"), True),
        (ReasoningStartEvent(message_id="m"), True),
        (ReasoningMessageStartEvent(message_id="m"), True),
        (ReasoningMessageChunkEvent(message_id="m", delta="x"), True),
        (TextMessageContentEvent(message_id="m", delta="x"), False),
    ],
)
async def test_every_event_that_opens_a_message_is_marked(event: BaseEvent, marked: bool) -> None:
    assert await _marked(_Native(FunctionToolResultEvent(_RESULT)), event) == [marked]
