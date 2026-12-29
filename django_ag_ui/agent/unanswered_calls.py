from __future__ import annotations

from collections.abc import Sequence

from ag_ui.core import Message, ToolMessage

from django_ag_ui.agent.calls_of import calls_of


def unanswered_calls(thread: Sequence[Message]) -> set[str]:
    """The ids of the calls in ``thread`` that no message of it holds the result of."""
    answered = {message.tool_call_id for message in thread if isinstance(message, ToolMessage)}
    return {call.id for message in thread for call in calls_of(message)} - answered


__all__ = ["unanswered_calls"]
