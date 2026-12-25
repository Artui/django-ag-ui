from __future__ import annotations

from collections.abc import Collection
from typing import Any

from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.ui._adapter import pending_tool_calls

from django_ag_ui.agent.utils import WAITING_MARK


async def held_approvals(
    steps: Any, thread_id: str, approved: Collection[str]
) -> list[ToolCallPart]:
    """The calls the last run to answer or ask again held, less any run since; the newest last."""
    ran: set[str] = set()
    held: list[ToolCallPart] = []
    for run in reversed(await steps.list_runs(conversation_id=thread_id)):
        snapshot = await steps.latest_snapshot(run_id=run.run_id, include_interrupted=True)
        messages = [] if snapshot is None else snapshot.messages
        last = next((m for m in reversed(messages) if isinstance(m, ModelResponse)), None)
        answered = last is not None and last.run_id == run.run_id
        if last is not None and (answered or await _completed(steps, run.run_id)):
            waiting = (last.metadata or {}).get(WAITING_MARK, {})
            asked = {call for call, kind in waiting.items() if kind == "approval"} - ran
            if held:
                asked &= {call.tool_call_id for call in held}
            held = [c for c in pending_tool_calls(messages) if c.tool_call_id in asked] + held
            if answered or not held:
                return held
            continue
        for call in approved:
            if await steps.get_tool_effect(run_id=run.run_id, tool_call_id=call) is not None:
                ran.add(call)
    return held


async def _completed(steps: Any, run_id: str) -> bool:
    """Whether the run ended by itself: one that failed can hold the mark of the run it resumed."""
    events = await steps.list_events(run_id=run_id)
    return any(event.kind == "run_completed" for event in events)


__all__ = ["held_approvals"]
