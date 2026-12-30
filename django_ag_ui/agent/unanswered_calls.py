from __future__ import annotations

from collections.abc import Sequence

from ag_ui.core import Message, ToolMessage

from django_ag_ui.agent.calls_of import calls_of


def unanswered_calls(thread: Sequence[Message]) -> set[str]:
    """The ids of the calls in ``thread`` that no later message of it holds the result of."""
    waiting: set[str] = set()
    for message in thread:
        if isinstance(message, ToolMessage):
            waiting.discard(message.tool_call_id)
        waiting |= {call.id for call in calls_of(message)}
    return waiting


__all__ = ["unanswered_calls"]
