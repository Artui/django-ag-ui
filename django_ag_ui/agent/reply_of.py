from __future__ import annotations

from ag_ui.core import AssistantMessage, Message, ToolMessage


def reply_of(message: Message) -> object:
    """What an answer or a tool's result says, whatever its id, and ``None`` for the rest."""
    if isinstance(message, ToolMessage):
        return message.tool_call_id
    if isinstance(message, AssistantMessage):
        return message.content or "", [call.id for call in message.tool_calls or []]
    return None


__all__ = ["reply_of"]
