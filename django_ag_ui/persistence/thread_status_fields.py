from __future__ import annotations

from typing import Any

from ag_ui.core import Interrupt
from django_spec_agents.persistence.types.run_waiting import RunWaiting
from django_spec_agents.persistence.types.thread_run_state import ThreadRunState
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus
from django_spec_agents.persistence.types.waiting_connector import WaitingConnector

from django_ag_ui.agent.stamp_connector_calls import CONNECTOR_FIELD

# pydantic-ai's prefix and reason (``approval_to_interrupt``), so a resume answers either.
_INTERRUPT_ID_PREFIX = "int-"
_INTERRUPT_REASON = "tool_call"


def thread_status_fields(
    state: ThreadRunState | None, *, resumable: bool = False
) -> dict[str, Any]:
    """A row's status keys from its run state, ``idle`` if none; ``run_id`` where resumable."""
    if state is None:
        return {"status": str(ThreadRunStatus.IDLE), "last_read_at": None}
    fields: dict[str, Any] = {
        "status": str(state.status),
        "last_read_at": None if state.last_read_at is None else state.last_read_at.isoformat(),
    }
    if state.status is ThreadRunStatus.FAILED:
        fields["reason"] = None if state.reason is None else str(state.reason)
    if state.status is ThreadRunStatus.WAITING:
        fields["interrupts"] = [_interrupt(waiting) for waiting in state.waiting]
        if resumable and state.last_run_id is not None:
            fields["run_id"] = state.last_run_id
    return fields


def _interrupt(waiting: RunWaiting) -> dict[str, Any]:
    metadata: dict[str, Any] = {"destructive": waiting.destructive, "kind": str(waiting.kind)}
    if waiting.connector is not None:
        metadata[CONNECTOR_FIELD] = _connector(waiting.connector)
    interrupt = Interrupt(
        id=f"{_INTERRUPT_ID_PREFIX}{waiting.tool_call_id}",
        reason=_INTERRUPT_REASON,
        message=waiting.summary,
        tool_call_id=waiting.tool_call_id,
        metadata=metadata,
    )
    return interrupt.model_dump(mode="json", by_alias=True, exclude_none=True)


def _connector(connector: WaitingConnector) -> dict[str, Any]:
    """Under the live stream's names, with ``canAlwaysAllow`` left out where unknown."""
    stamp: dict[str, Any] = {
        "id": connector.id,
        "name": connector.name,
        "host": connector.host,
        "editable": connector.editable,
        "sharedCredential": connector.shared_credential,
    }
    if connector.can_always_allow is not None:
        stamp["canAlwaysAllow"] = connector.can_always_allow
    return stamp


__all__ = ["thread_status_fields"]
