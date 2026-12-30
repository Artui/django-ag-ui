from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, replace
from typing import TypeGuard

from pydantic_ai.messages import (
    CompactionPart,
    ModelMessage,
    ModelRequest,
    ModelRequestPart,
    UserPromptPart,
)
from pydantic_ai.ui._adapter import pending_tool_calls
from pydantic_ai.ui._utils import set_ui_message_id

from django_ag_ui.agent.client_prompts_of import client_prompts_of
from django_ag_ui.agent.is_tool_result import is_tool_result
from django_ag_ui.agent.types.client_prompt import ClientPrompt
from django_ag_ui.agent.with_revocations import with_revocations
from django_ag_ui.constants import CLIENT_FILES_KEY, CLIENT_METADATA_KEY

_Sent = tuple[UserPromptPart, ClientPrompt]


def with_prompts_ahead(
    history: Sequence[ModelMessage], name: str, *, stored: bool
) -> list[ModelMessage] | None:
    """``None`` for the ``stored`` thread, which is read as posted and so holds no open call."""
    for index, message in enumerate(history):
        sent = _sent(message)
        at = next((i for i, (_, held) in enumerate(sent) if held.id == name), None)
        if at is None:
            continue
        ahead = _ahead(message, sent, at)
        kept = [*history[:index], *ahead]
        if stored and not pending_tool_calls(kept) and _may_tell_more([*history[:index], message]):
            return None
        return with_revocations(history, kept)
    return None


def _sent(message: ModelMessage) -> list[_Sent]:
    if not isinstance(message, ModelRequest) or ClientPrompt.KEY not in (message.metadata or {}):
        return []
    return [(part, held) for part, held in client_prompts_of(message) if held is not None]


def _may_tell_more(history: Sequence[ModelMessage]) -> bool:
    """A summary may tell of turns after those that it stands ahead of."""
    return any(_is_summary(part) for message in history for part in message.parts)


def _is_summary(part: object) -> TypeGuard[CompactionPart]:
    """A truncation only notes that turns were left out."""
    return isinstance(part, CompactionPart) and getattr(part, "kind", "summary") != "truncation"


def _ahead(message: ModelMessage, sent: Sequence[_Sent], at: int) -> list[ModelMessage]:
    """What stays of the request: the prompts ahead, or its summary and tool results."""
    if not at:
        held: list[ModelRequestPart] = [
            part for part in message.parts if is_tool_result(part) or _is_summary(part)
        ]
        return [ModelRequest(parts=held)] if held else []
    stop = next(i for i, part in enumerate(message.parts) if part is sent[at][0])
    parts = [
        *message.parts[:stop],
        *(part for part in message.parts[stop:] if is_tool_result(part)),
    ]
    drop = (CLIENT_FILES_KEY, CLIENT_METADATA_KEY, "__pydantic_ai__")
    marks = {k: v for k, v in (message.metadata or {}).items() if k not in drop}
    last = sent[at - 1][1]
    marks |= {
        ClientPrompt.KEY: [asdict(held) for _, held in sent[:at]],
        CLIENT_FILES_KEY: last.files,
    }
    if last.metadata is not None:
        marks[CLIENT_METADATA_KEY] = last.metadata
    one = replace(message, parts=parts, metadata=marks)
    if last.id:
        set_ui_message_id(one, last.id)
    return [one]


__all__ = ["with_prompts_ahead"]
