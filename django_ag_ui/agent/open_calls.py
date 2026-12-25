from __future__ import annotations

from ag_ui.core import RunAgentInput
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.ui._adapter import pending_tool_calls

from django_ag_ui.agent.outcome_agui_adapter import OutcomeAGUIAdapter
from django_ag_ui.agent.without_subagent_messages import without_subagent_messages


def open_calls(run_input: RunAgentInput) -> list[ToolCallPart]:
    """Every response's unanswered calls, since the adapter can join an earlier one to the last."""
    history = OutcomeAGUIAdapter.load_messages(without_subagent_messages(run_input).messages)
    responses = [at for at, held in enumerate(history) if isinstance(held, ModelResponse)]
    ends = [*responses, len(history)]
    return [call for end in ends for call in pending_tool_calls(history[:end])]


__all__ = ["open_calls"]
