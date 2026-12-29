from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from ag_ui.core import Message, UserMessage
from pydantic_ai.messages import ModelMessage, ModelRequest, UserPromptPart

from django_ag_ui.agent.is_kept_copy import is_kept_copy
from django_ag_ui.agent.said_prompt_of import said_prompt_of
from django_ag_ui.agent.types.said_prompt import SaidPrompt


def history_prompts(
    history: Sequence[ModelMessage], dumped: Sequence[Message]
) -> dict[str, SaidPrompt]:
    parts = [
        part
        for message in history
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart)
    ]
    said = [said_prompt_of(message) for message in dumped if isinstance(message, UserMessage)]
    if len(said) != len(parts):
        return {}
    copied = [is_kept_copy(part) for part in parts]
    # Every copy that was cut is as long as the limit, so one shorter than another is whole.
    limit = max((len(one.text) for one, copy in zip(said, copied, strict=True) if copy), default=0)
    return {
        one.id: replace(one, shortened=copy and len(one.text) == limit)
        for one, copy in zip(said, copied, strict=True)
    }


__all__ = ["history_prompts"]
