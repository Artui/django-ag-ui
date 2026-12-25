from __future__ import annotations

from collections.abc import Collection
from typing import Any

from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.ui._adapter import pending_tool_calls

from django_ag_ui.agent.ended_by_itself import ended_by_itself
from django_ag_ui.agent.utils import WAITING_MARK


async def held_approvals(
    steps: Any, thread_id: str, approved: Collection[str]
) -> tuple[str | None, list[ToolCallPart]]:
    """The run that asked, and the calls it holds, less any run since, as last held last."""
    asked_by: str | None = None
    ran: set[str] = set()
    held: list[ToolCallPart] = []
    for run in reversed(await steps.list_runs(conversation_id=thread_id)):
        snapshot = await steps.latest_snapshot(run_id=run.run_id, include_interrupted=True)
        messages = [] if snapshot is None else snapshot.messages
        last = next((m for m in reversed(messages) if isinstance(m, ModelResponse)), None)
        answered = last is not None and last.run_id == run.run_id
        if last is not None and (answered or await ended_by_itself(steps, run.run_id)):
            waiting = (last.metadata or {}).get(WAITING_MARK, {})
            asked = {call for call, kind in waiting.items() if kind == "approval"} - ran
            if held:
                asked &= {call.tool_call_id for call in held}
            held = [c for c in pending_tool_calls(messages) if c.tool_call_id in asked] + held
            asked_by = asked_by or run.run_id
            if answered or not held:
                return asked_by, held
            continue
        for call in approved:
            if await steps.get_tool_effect(run_id=run.run_id, tool_call_id=call) is not None:
                ran.add(call)
    return asked_by, held


__all__ = ["held_approvals"]
