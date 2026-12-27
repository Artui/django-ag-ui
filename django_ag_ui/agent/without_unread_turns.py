from __future__ import annotations

from collections.abc import Collection, Sequence

from ag_ui.core import AssistantMessage, Message, ReasoningMessage, ToolMessage, UserMessage

from django_ag_ui.agent.is_sent_by_tool import is_sent_by_tool
from django_ag_ui.agent.types.thread_prompt import ThreadPrompt


def without_unread_turns(
    messages: Sequence[Message],
    listed: Sequence[ThreadPrompt],
    run: Sequence[tuple[Message, bool]],
    *,
    replaced: Collection[str],
    whole: bool,
) -> list[Message]:
    """``messages`` less what ``run`` did not read: turns, and answers to ``replaced`` prompts."""
    prompts = {prompt.id: prompt for prompt in listed}
    shown = {message.id for message, posted in run if posted}
    texts = {str(m.content) for m, posted in run if isinstance(m, UserMessage) and not posted}
    read = [_reply(message) for message, _ in run]
    out: list[Message] = []
    since = other = edited = False
    for message in messages:
        if isinstance(message, UserMessage):
            prompt = prompts.get(message.id)
            since = since or (prompt is not None and message.id in shown)
            told = str(message.content) in texts or is_sent_by_tool(message)
            other = whole and since and prompt is None and not told
            edited = since and prompt is not None and not all(prompt.likeness(message))
            edited = edited and message.id in replaced
        reply = _reply(message)
        if not other and (not edited or reply is None or reply in read):
            out.append(message)
    return out


def _reply(message: Message) -> object:
    if isinstance(message, ToolMessage):
        return message.tool_call_id
    if isinstance(message, AssistantMessage):
        return message.content or "", [call.id for call in message.tool_calls or []]
    return message.content if isinstance(message, ReasoningMessage) else None


__all__ = ["without_unread_turns"]
