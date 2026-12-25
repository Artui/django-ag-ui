from __future__ import annotations

from typing import Any

from django.http import HttpRequest
from django_spec_agents.persistence.types.run_store import RunStore
from django_spec_agents.persistence.types.thread_run_state import ThreadRunState
from pydantic_ai.messages import ToolCallPart
from pydantic_ai.ui._adapter import pending_tool_calls

from django_ag_ui.agent.logged_calls import logged_calls
from django_ag_ui.agent.utils import parked_run


async def parked_approvals(
    runs: RunStore, steps: Any, state: ThreadRunState, *, request: HttpRequest
) -> list[ToolCallPart]:
    """The calls ``state`` is parked on for approval, from the run's snapshot or else its log."""
    run_id = parked_run(state)
    if run_id is None:
        return []
    snapshot = None
    if steps is not None:
        snapshot = await steps.latest_snapshot(run_id=run_id, include_interrupted=True)
    if snapshot is None:
        calls = await logged_calls(runs, run_id, request=request)
    else:
        calls = pending_tool_calls(snapshot.messages)
    held = {call.tool_call_id for call in state.waiting if call.kind == "approval"}
    return [call for call in calls if call.tool_call_id in held]


__all__ = ["parked_approvals"]
