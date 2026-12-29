from __future__ import annotations

from ag_ui.core import AssistantMessage, Message, ReasoningMessage, ToolMessage


def message_key(message: Message) -> object:
    """What names ``message`` in a run's log and in its snapshot alike, whose ids differ."""
    if isinstance(message, ToolMessage):
        return "result", message.tool_call_id
    if isinstance(message, AssistantMessage) and message.tool_calls:
        return "calls", tuple(call.id for call in message.tool_calls)
    if isinstance(message, (AssistantMessage, ReasoningMessage)):
        return message.role, (message.content or "").replace("\n", "")
    return message.role, message.id


__all__ = ["message_key"]
