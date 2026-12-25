from __future__ import annotations

from collections.abc import Collection
from typing import Any

from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.ui._adapter import pending_tool_calls

from django_ag_ui.agent.utils import WAITING_MARK


async def held_approvals(
    steps: Any, thread_id: str, approved: Collection[str]
) -> list[ToolCallPart]:
    """The calls the last run the model answered held for approval, less any run since."""
    ran: set[str] = set()
    for run in reversed(await steps.list_runs(conversation_id=thread_id)):
        snapshot = await steps.latest_snapshot(run_id=run.run_id, include_interrupted=True)
        messages = [] if snapshot is None else snapshot.messages
        last = next((m for m in reversed(messages) if isinstance(m, ModelResponse)), None)
        if last is not None and last.run_id == run.run_id:
            waiting = (last.metadata or {}).get(WAITING_MARK, {})
            held = {call for call, kind in waiting.items() if kind == "approval"} - ran
            return [call for call in pending_tool_calls(messages) if call.tool_call_id in held]
        for call in approved:
            if await steps.get_tool_effect(run_id=run.run_id, tool_call_id=call) is not None:
                ran.add(call)
    return []


__all__ = ["held_approvals"]
