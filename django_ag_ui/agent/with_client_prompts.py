from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import asdict

from ag_ui.core import ActivityMessage, Message, UserMessage
from pydantic_ai.messages import ModelMessage, UserPromptPart
from pydantic_ai.ui.ag_ui._utils import UPLOADED_FILE_ACTIVITY_TYPE

from django_ag_ui.agent.types.client_prompt import ClientPrompt


def with_client_prompts(
    loaded: list[ModelMessage],
    posted: Sequence[Message],
    load: Callable[[Sequence[Message]], list[ModelMessage]],
) -> list[ModelMessage]:
    # A request already marked came out of an enqueued-messages activity (server bytes).
    enqueued = [message for message in loaded if ClientPrompt.KEY in (message.metadata or {})]
    for message in enqueued:
        marks = message.metadata or {}
        message.metadata = {k: v for k, v in marks.items() if k != ClientPrompt.KEY}
    names = [message.id for message in posted if isinstance(message, UserMessage)]
    if len(names) > len(set(names)):
        return loaded
    sent = [message for message in loaded if not any(message is one for one in enqueued)]
    parts = [part for message in sent for part in _prompts(message)]
    asked = [message for message in posted if _may_load_a_prompt(message)]
    senders = [message for message in asked if any(map(_prompts, load([message])))]
    held = {id(part): _said(part, by) for part, by in zip(parts, senders, strict=True)}
    for message in sent:
        if prompts := [asdict(held[id(part)]) for part in _prompts(message)]:
            message.metadata = {**(message.metadata or {}), ClientPrompt.KEY: prompts}
    return loaded


def _may_load_a_prompt(message: Message) -> bool:
    """Whether ``message`` loads into one prompt, unless it holds nothing the adapter can use."""
    if isinstance(message, ActivityMessage):
        return message.activity_type == UPLOADED_FILE_ACTIVITY_TYPE
    return isinstance(message, UserMessage)


def _said(part: UserPromptPart, by: Message) -> ClientPrompt:
    if isinstance(by, UserMessage):
        return ClientPrompt.of(part, by.id, by.metadata)
    return ClientPrompt.of(part)


def _prompts(message: ModelMessage) -> list[UserPromptPart]:
    return [part for part in message.parts if isinstance(part, UserPromptPart)]


__all__ = ["with_client_prompts"]
