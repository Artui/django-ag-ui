from __future__ import annotations

from typing import Any

from django.http import HttpRequest
from django_spec_agents.persistence.types.run_store import RunStore
from django_spec_agents.persistence.types.thread_run_state import ThreadRunState
from pydantic_ai.messages import ModelResponse, ToolCallPart

from django_ag_ui.agent.logged_calls import logged_calls
from django_ag_ui.agent.utils import parked_run
from django_ag_ui.agent.waiting_approvals import waiting_approvals


async def parked_approvals(
    runs: RunStore, steps: Any, state: ThreadRunState, *, request: HttpRequest
) -> list[ToolCallPart]:
    """The calls ``state`` is parked on for approval, as each run held them, the newest last."""
    run_id = parked_run(state)
    if run_id is None:
        return []
    held = {call.tool_call_id for call in state.waiting if call.kind == "approval"}
    snapshot = None
    if steps is not None:
        snapshot = await steps.latest_snapshot(run_id=run_id, include_interrupted=True)
    if snapshot is None:
        return await logged_calls(runs, run_id, held, thread_id=state.thread_id, request=request)
    kept = waiting_approvals(snapshot.messages, state)
    responses = [m for m in snapshot.messages if isinstance(m, ModelResponse)]
    if all(response.run_id == run_id for response in responses[-1:]):
        return kept
    logged = await logged_calls(runs, run_id, held, thread_id=state.thread_id, request=request)
    return [*logged, *kept]


__all__ = ["parked_approvals"]
