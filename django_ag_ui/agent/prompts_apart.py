from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import replace
from typing import Any

from pydantic_ai.messages import ModelMessage, UserPromptPart
from pydantic_ai.ui._utils import get_ui_message_id, set_ui_message_id, without_ui_message_id

from django_ag_ui.agent.client_prompts_of import client_prompts_of
from django_ag_ui.agent.types.client_prompt import ClientPrompt
from django_ag_ui.constants import CLIENT_FILES_KEY, CLIENT_METADATA_KEY


def prompts_apart(history: Sequence[ModelMessage]) -> list[ModelMessage]:
    """``history``, each recorded prompt in a request of its own, less those the server added."""
    named = {name for message in history if (name := get_ui_message_id(message))}
    said: set[tuple[str, str]] = set()
    out: list[ModelMessage] = []
    for message in history:
        own, prompts = get_ui_message_id(message), client_prompts_of(message)
        earlier = set(said)
        said |= {(prompt.id, prompt.text) for _, prompt in prompts if prompt and prompt.id}
        if ClientPrompt.KEY not in (message.metadata or {}):
            out.append(message)
            continue
        held = {id(part): prompt for part, prompt in prompts if prompt and prompt.id}
        dropped = _left_out(prompts, own, earlier)
        parts: list[Any] = []
        for part in message.parts:
            if id(part) in dropped:
                continue
            parts.append(part)
            prompt = held.get(id(part))
            if prompt and (prompt.id == own or prompt.id not in named):
                out.append(_of_prompt(message, parts, prompt))
                named.add(prompt.id)
                own = None if prompt.id == own else own
                parts = []
        if parts:
            rest = replace(message, parts=parts)
            out.append(rest if own else without_ui_message_id(rest))
    return out


def _left_out(
    prompts: Sequence[tuple[UserPromptPart, ClientPrompt | None]],
    own: str | None,
    earlier: Collection[tuple[str, str]],
) -> set[int]:
    """The server's prompts, and the copies of one the thread holds where it was first sent."""
    latest = {prompt.id: id(part) for part, prompt in prompts if prompt is not None}
    return {
        id(part)
        for part, prompt in prompts
        if prompt is None
        or (prompt.id and latest[prompt.id] != id(part))
        or (prompt.id != own and (prompt.id, prompt.text) in earlier)
    }


def _of_prompt(message: ModelMessage, parts: list[Any], prompt: ClientPrompt) -> ModelMessage:
    """The request that ends on ``prompt``, marked as one it was posted in alone."""
    metadata = {k: v for k, v in (message.metadata or {}).items() if k != ClientPrompt.KEY}
    metadata |= {CLIENT_FILES_KEY: prompt.files, CLIENT_METADATA_KEY: prompt.metadata}
    run_id = prompt.run_id or message.run_id
    request = replace(message, parts=parts, metadata=metadata, run_id=run_id)
    set_ui_message_id(request, prompt.id)
    return request


__all__ = ["prompts_apart"]
