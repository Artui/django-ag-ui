from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, replace
from typing import Any

from ag_ui.core import Message
from pydantic_ai.messages import ModelMessage, ModelRequest
from pydantic_ai.ui._utils import get_ui_message_id, set_ui_message_id

from django_ag_ui.agent.client_prompts_of import client_prompts_of
from django_ag_ui.agent.continued_history import continued_history
from django_ag_ui.agent.types.client_prompt import ClientPrompt
from django_ag_ui.constants import CLIENT_FILES_KEY, CLIENT_METADATA_KEY


def with_prompts_ahead(history: list[Any], posted: Sequence[Message]) -> list[Any]:
    """``history`` cut where ``posted`` cuts it, less only the prompts from the one sent again."""
    kept, _ = continued_history(history, posted)
    at = next((i for i, m in enumerate(history) if i >= len(kept) or kept[i] is not m), None)
    if at is None:
        return history
    ahead = _ahead(history[at])
    return history if ahead is None else [*history[:at], ahead]


def _ahead(message: ModelMessage) -> ModelRequest | None:
    if not isinstance(message, ModelRequest) or ClientPrompt.KEY not in (message.metadata or {}):
        return None
    name = get_ui_message_id(message)
    sent = [(part, held) for part, held in client_prompts_of(message) if held is not None]
    at = next((i for i, (_, held) in enumerate(sent) if held.id == name), 0)
    if not at:
        return None
    stop = next(i for i, part in enumerate(message.parts) if part is sent[at][0])
    drop = (CLIENT_FILES_KEY, CLIENT_METADATA_KEY, "__pydantic_ai__")
    marks = {k: v for k, v in (message.metadata or {}).items() if k not in drop}
    last = sent[at - 1][1]
    marks |= {
        ClientPrompt.KEY: [asdict(held) for _, held in sent[:at]],
        CLIENT_FILES_KEY: last.files,
    }
    if last.metadata is not None:
        marks[CLIENT_METADATA_KEY] = last.metadata
    one = replace(message, parts=list(message.parts[:stop]), metadata=marks)
    if last.id:
        set_ui_message_id(one, last.id)
    return one


__all__ = ["with_prompts_ahead"]
