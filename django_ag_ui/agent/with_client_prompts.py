from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import asdict

from ag_ui.core import Message, UserMessage
from pydantic_ai.messages import ModelMessage, UserPromptPart

from django_ag_ui.agent.types.client_prompt import ClientPrompt


def with_client_prompts(
    loaded: list[ModelMessage],
    posted: Sequence[Message],
    load: Callable[[Sequence[Message]], list[ModelMessage]],
) -> list[ModelMessage]:
    users = [message for message in posted if isinstance(message, UserMessage)]
    # A request already marked came out of an enqueued-messages activity (server bytes).
    enqueued = [message for message in loaded if ClientPrompt.KEY in (message.metadata or {})]
    for message in enqueued:
        marks = message.metadata or {}
        message.metadata = {k: v for k, v in marks.items() if k != ClientPrompt.KEY}
    held = [(m, _prompts(m)) for m in loaded if not any(m is one for one in enqueued)]
    if sum(len(parts) for _, parts in held) != len(users):
        users = [user for user in users if any(map(_prompts, load([user])))]
    names = iter(users)
    for message, parts in held:
        prompts = [
            ClientPrompt.of(part, user.id, user.metadata)
            for part, user in zip(parts, names, strict=False)
        ]
        if prompts:
            message.metadata = {
                **(message.metadata or {}),
                ClientPrompt.KEY: [asdict(prompt) for prompt in prompts],
            }
    return loaded


def _prompts(message: ModelMessage) -> list[UserPromptPart]:
    return [part for part in message.parts if isinstance(part, UserPromptPart)]


__all__ = ["with_client_prompts"]
