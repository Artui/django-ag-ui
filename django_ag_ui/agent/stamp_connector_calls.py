from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from typing import Any

from ag_ui.core import BaseEvent, Interrupt, RunFinishedEvent, ToolCallStartEvent

CONNECTOR_FIELD = "connector"
"""The ``metadata`` key a connector tool's ``TOOL_CALL_START`` and approval interrupt carry.

Its value is ``{"id", "name", "host", "editable", "sharedCredential"}``: the connector's primary
key, name and URL host, whether the caller's ``can_write`` admits it, and whether it connects with
one shared credential.
"""


async def stamp_connector_calls(
    stream: AsyncIterator[BaseEvent], calls: Mapping[str, Mapping[str, Any]]
) -> AsyncIterator[BaseEvent]:
    """Forward ``stream``, naming the connector on each of its tools' calls and approvals."""
    by_call: dict[str, Mapping[str, Any]] = {}
    async for event in stream:
        if isinstance(event, ToolCallStartEvent) and event.tool_call_name in calls:
            by_call[event.tool_call_id] = calls[event.tool_call_name]
            event = _with(event, by_call[event.tool_call_id])
        elif isinstance(event, RunFinishedEvent) and by_call:
            event = _interrupts_stamped(event, by_call)
        yield event


def _with(item: Any, connector: Mapping[str, Any]) -> Any:
    metadata = {**(item.metadata or {}), CONNECTOR_FIELD: dict(connector)}
    return item.model_copy(update={"metadata": metadata})


def _interrupts_stamped(
    event: RunFinishedEvent, by_call: Mapping[str, Mapping[str, Any]]
) -> RunFinishedEvent:
    outcome = event.outcome
    interrupts = getattr(outcome, "interrupts", None)
    if outcome is None or not interrupts:
        return event
    stamped = [_interrupt(interrupt, by_call) for interrupt in interrupts]
    return event.model_copy(update={"outcome": outcome.model_copy(update={"interrupts": stamped})})


def _interrupt(interrupt: Interrupt, by_call: Mapping[str, Mapping[str, Any]]) -> Interrupt:
    connector = by_call.get(interrupt.tool_call_id or "")
    return interrupt if connector is None else _with(interrupt, connector)


__all__ = ["CONNECTOR_FIELD", "stamp_connector_calls"]
