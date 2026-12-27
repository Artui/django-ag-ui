from __future__ import annotations

from collections.abc import Sequence

from ag_ui.core import AssistantMessage, Message, ToolMessage, UserMessage

from django_ag_ui.agent.is_sent_by_tool import is_sent_by_tool
from django_ag_ui.agent.types.thread_prompt import ThreadPrompt


def is_unbranched(
    thread: Sequence[Message],
    listed: Sequence[ThreadPrompt],
    run: Sequence[Message],
    *,
    whole: bool,
    ended: bool = False,
) -> bool:
    """Whether ``run`` went on from ``thread``, whose other turns were there when it was saved."""
    names = [prompt.id for prompt in listed]
    left = [reply for message in run if (reply := _reply(message)) is not None]
    read = {str(message.content) for message in run if isinstance(message, UserMessage)}
    asked: list[str] = []
    last: object = None
    said: object = None
    by_tool = other = skipped = False
    for message in thread:
        reply = _reply(message)
        if isinstance(message, UserMessage) and message.id in names:
            asked.append(message.id)
            by_tool = other = False
        elif other:
            continue
        elif whole and left and reply == left[0]:
            said = reply if by_tool else None
            left.pop(0)
            by_tool = isinstance(message, ToolMessage)
        elif isinstance(message, UserMessage) or (whole and reply is not None):
            sent = by_tool and (is_sent_by_tool(message) or str(message.content) in read)
            other = not sent and reply is None
            skipped |= other
            if not by_tool and reply is not None and reply != said:
                return False
        elif reply is not None:
            last, by_tool = reply, isinstance(message, ToolMessage)
    held = names if skipped else names[: len(asked)]
    if ended and (left or asked != names):
        return False
    return not other and asked == held and (last is None or last in left)


def _reply(message: Message) -> object:
    if isinstance(message, ToolMessage):
        return message.tool_call_id
    if isinstance(message, AssistantMessage):
        return message.content or "", [call.id for call in message.tool_calls or []]
    return None


__all__ = ["is_unbranched"]
