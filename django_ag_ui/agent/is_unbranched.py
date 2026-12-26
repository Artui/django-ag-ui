from __future__ import annotations

from collections.abc import Sequence

from ag_ui.core import AssistantMessage, Message, ToolMessage, UserMessage

from django_ag_ui.agent.types.thread_prompt import ThreadPrompt


def is_unbranched(
    thread: Sequence[Message], listed: Sequence[ThreadPrompt], run: Sequence[Message]
) -> bool:
    """Whether ``run`` went on from ``thread``: no other run has answered in it since."""
    names = {prompt.id for prompt in listed}
    asked = [m.id for m in thread if isinstance(m, UserMessage) and m.id in names]
    replies = [said for message in thread if (said := _reply(message)) is not None]
    began = [prompt.id for prompt in listed[: len(asked)]]
    return asked == began and (not replies or replies[-1] in [_reply(message) for message in run])


def _reply(message: Message) -> object:
    if isinstance(message, ToolMessage):
        return message.tool_call_id
    if isinstance(message, AssistantMessage):
        return message.content, [call.id for call in message.tool_calls or []]
    return None


__all__ = ["is_unbranched"]
