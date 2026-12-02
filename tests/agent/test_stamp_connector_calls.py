from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from ag_ui.core import (
    BaseEvent,
    Interrupt,
    RunFinishedEvent,
    RunFinishedInterruptOutcome,
    RunFinishedSuccessOutcome,
    ToolCallStartEvent,
)

from django_ag_ui.agent.stamp_connector_calls import CONNECTOR_FIELD, stamp_connector_calls

_LINEAR = {"id": "7", "name": "Linear", "host": "linear.example"}


async def _stream(*events: BaseEvent) -> AsyncIterator[BaseEvent]:
    for event in events:
        yield event


async def _stamped(*events: BaseEvent) -> list[Any]:
    calls = {"linear__search": _LINEAR}
    return [event async for event in stamp_connector_calls(_stream(*events), calls)]


def _start(call_id: str, name: str) -> ToolCallStartEvent:
    return ToolCallStartEvent(tool_call_id=call_id, tool_call_name=name, metadata={"kept": 1})


def _finished(*interrupts: Interrupt) -> RunFinishedEvent:
    return RunFinishedEvent(
        thread_id="t", run_id="r", outcome=RunFinishedInterruptOutcome(interrupts=list(interrupts))
    )


def _interrupt(call_id: str) -> Interrupt:
    return Interrupt(id=f"i-{call_id}", reason="tool_call", tool_call_id=call_id)


async def test_a_connector_call_and_its_approval_name_the_connector() -> None:
    out = await _stamped(
        _start("c1", "linear__search"),
        _start("c2", "own_tool"),
        _finished(_interrupt("c1"), _interrupt("c2")),
    )
    assert out[0].metadata == {"kept": 1, CONNECTOR_FIELD: _LINEAR}
    assert out[1].metadata == {"kept": 1}
    first, second = out[2].outcome.interrupts
    assert first.metadata == {CONNECTOR_FIELD: _LINEAR}
    assert second.metadata is None


async def test_a_run_without_connector_calls_passes_through() -> None:
    finished = _finished(_interrupt("c2"))
    out = await _stamped(_start("c2", "own_tool"), finished)
    assert out[1] is finished


async def test_a_finished_run_without_interrupts_passes_through() -> None:
    success = RunFinishedEvent(thread_id="t", run_id="r", outcome=RunFinishedSuccessOutcome())
    bare = RunFinishedEvent(thread_id="t", run_id="r")
    out = await _stamped(_start("c1", "linear__search"), success, bare)
    assert out[1] is success
    assert out[2] is bare
