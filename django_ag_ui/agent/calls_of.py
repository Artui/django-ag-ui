from __future__ import annotations

from collections.abc import Sequence

from ag_ui.core import AssistantMessage, Message, ToolCall


def calls_of(message: Message) -> Sequence[ToolCall]:
    """The tool calls that ``message`` makes: none, unless it is an answer."""
    return (message.tool_calls or ()) if isinstance(message, AssistantMessage) else ()


__all__ = ["calls_of"]
