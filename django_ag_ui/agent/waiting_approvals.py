from __future__ import annotations

from collections.abc import Sequence

from django_spec_agents.persistence.types.thread_run_state import ThreadRunState
from pydantic_ai.messages import ModelMessage, ToolCallPart
from pydantic_ai.ui._adapter import pending_tool_calls


def waiting_approvals(
    messages: Sequence[ModelMessage], state: ThreadRunState
) -> list[ToolCallPart]:
    """The calls ``messages`` leave open that ``state`` waits to have approved."""
    held = {call.tool_call_id for call in state.waiting if call.kind == "approval"}
    return [call for call in pending_tool_calls(messages) if call.tool_call_id in held]


__all__ = ["waiting_approvals"]
