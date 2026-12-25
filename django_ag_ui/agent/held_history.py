from __future__ import annotations

from typing import Any

from ag_ui.core import RunAgentInput, ToolMessage
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.ui._adapter import pending_tool_calls

from django_ag_ui.agent.continued_history import continued_history
from django_ag_ui.agent.ended_by_itself import ended_by_itself
from django_ag_ui.agent.utils import WAITING_MARK


async def held_history(
    steps: Any, run_input: RunAgentInput, *, run_id: str, claims: bool
) -> list[ModelMessage] | None:
    """The run's open end, as its snapshot holds it, if ``run_input`` answers its calls."""
    snapshot = await steps.latest_snapshot(run_id=run_id, include_interrupted=True)
    history: list[ModelMessage] = [] if snapshot is None else list(snapshot.messages)
    last = next((m for m in reversed(history) if isinstance(m, ModelResponse)), None)
    if last is None or (last.run_id != run_id and not await ended_by_itself(steps, run_id)):
        return None
    waiting = (last.metadata or {}).get(WAITING_MARK)
    if waiting is None or (claims and waiting):
        return None
    _, new_turn = continued_history(history, run_input.messages)
    pending = {call.tool_call_id for call in pending_tool_calls(history)}
    held = {call for call in pending if waiting.get(call) == "approval"}
    resumed = {entry.interrupt_id.removeprefix("int-") for entry in run_input.resume or ()}
    told = pending & {m.tool_call_id for m in new_turn if isinstance(m, ToolMessage)}
    if not (resumed or told) or not resumed <= held or told & held:
        return None
    if resumed and (snapshot.conversation_id != run_input.thread_id or _edits(run_input)):
        return None
    return history


def _edits(run_input: RunAgentInput) -> bool:
    """Whether an answer replaces the arguments of the call it approves."""
    return any(
        isinstance(entry.payload, dict) and entry.payload.get("editedArgs") is not None
        for entry in run_input.resume or ()
    )


__all__ = ["held_history"]
