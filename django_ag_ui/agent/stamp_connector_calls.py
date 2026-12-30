from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from typing import Any

from ag_ui.core import (
    ActivitySnapshotEvent,
    BaseEvent,
    Interrupt,
    RunFinishedEvent,
    RunStartedEvent,
    ToolCallStartEvent,
)

from django_ag_ui.agent.connectors_need_connect import connectors_need_connect
from django_ag_ui.constants import CONNECT_DOMAINS_FIELD, MCP_APPS_ACTIVITY_TYPE

CONNECTOR_FIELD = "connector"
"""The ``metadata`` key of a connector tool's ``TOOL_CALL_START`` and of its approval interrupt.

Its value is ``{"id", "name", "host", "editable", "sharedCredential"}``: the connector's primary
key, name and URL host, whether the caller's ``can_write`` admits it, and whether it connects with
one shared credential. ``canAlwaysAllow`` beside them says whether the caller may always allow
the call's own tool, and is left out when the policy raised. The thread list's interrupt for a
parked call carries the same value, as the run stopped. No other place that names a connector has
``canAlwaysAllow``.
"""


_SERVER_PREFIX = "connector-"


async def stamp_connector_calls(
    stream: AsyncIterator[BaseEvent],
    calls: Mapping[str, Mapping[str, Any]],
    views: Mapping[str, list[str]] | None = None,
    needs_connect: Mapping[str, Mapping[str, Any]] | None = None,
) -> AsyncIterator[BaseEvent]:
    """Name the connector on its calls, approvals and views; announce the unconnected once."""
    by_call: dict[str, Mapping[str, Any]] = {}
    started = announced = False
    async for event in stream:
        if started and needs_connect and not announced:
            announced = True
            yield connectors_need_connect(needs_connect.values())
        started = started or isinstance(event, RunStartedEvent)
        if isinstance(event, ToolCallStartEvent) and event.tool_call_name in calls:
            by_call[event.tool_call_id] = calls[event.tool_call_name]
            event = _with(event, by_call[event.tool_call_id])
        elif isinstance(event, RunFinishedEvent) and by_call:
            event = _interrupts_stamped(event, by_call)
        elif isinstance(event, ActivitySnapshotEvent) and views is not None:
            event = _view_stamped(event, calls, views)
        yield event


def _view_stamped(
    event: ActivitySnapshotEvent,
    calls: Mapping[str, Mapping[str, Any]],
    views: Mapping[str, list[str]],
) -> ActivitySnapshotEvent:
    content = event.content
    server_id = content.get("serverId") if isinstance(content, dict) else None
    if event.activity_type != MCP_APPS_ACTIVITY_TYPE or not str(server_id).startswith(
        _SERVER_PREFIX
    ):
        return event
    connector_id = str(server_id).removeprefix(_SERVER_PREFIX)
    connector = next((c for c in calls.values() if c["id"] == connector_id), None)
    if connector is None or connector_id not in views:
        return event
    shown = {key: value for key, value in connector.items() if key != "canAlwaysAllow"}
    stamp = {CONNECTOR_FIELD: shown, CONNECT_DOMAINS_FIELD: list(views[connector_id])}
    return event.model_copy(update={"content": {**content, **stamp}})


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
