from __future__ import annotations

from collections.abc import Sequence

from ag_ui.core import Message

from django_ag_ui.agent.is_sent_by_tool import is_sent_by_tool


def without_tool_messages(messages: Sequence[Message]) -> list[Message]:
    """``messages`` without those a host tool sent itself, which the model never said."""
    return [message for message in messages if not is_sent_by_tool(message)]


__all__ = ["without_tool_messages"]
