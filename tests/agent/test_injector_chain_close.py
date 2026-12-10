from __future__ import annotations

import asyncio
import gc
from collections.abc import AsyncIterator
from typing import Any

from ag_ui.core import BaseEvent, TextMessageStartEvent

from django_ag_ui.agent.inject_compaction_events import inject_compaction_events
from django_ag_ui.agent.inject_invalidation_events import inject_invalidation_events
from django_ag_ui.agent.inject_subagent_events import inject_subagent_events


async def _source() -> AsyncIterator[BaseEvent]:
    for index in range(10):
        yield TextMessageStartEvent(message_id=f"m{index}")
        await asyncio.sleep(0)


async def test_a_consumer_that_stops_early_logs_no_reset_error() -> None:
    loop = asyncio.get_running_loop()
    logged: list[Any] = []
    previous = loop.get_exception_handler()
    loop.set_exception_handler(lambda _loop, context: logged.append(context.get("exception")))
    try:
        stream = inject_subagent_events(
            inject_invalidation_events(inject_compaction_events(_source()))
        )
        for _ in range(2):
            await anext(stream)
        await stream.aclose()
        for _ in range(5):
            gc.collect()
            await asyncio.sleep(0.01)
    finally:
        loop.set_exception_handler(previous)

    assert not [error for error in logged if isinstance(error, ValueError)]
