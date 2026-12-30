from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, replace

from pydantic_ai._capability_loads import keep_capability_revocations
from pydantic_ai.messages import (
    CompactionPart,
    ModelMessage,
    ModelRequest,
    ModelRequestPart,
    ModelResponse,
    UserPromptPart,
)
from pydantic_ai.ui._utils import set_ui_message_id

from django_ag_ui.agent.client_prompts_of import client_prompts_of
from django_ag_ui.agent.is_tool_result import is_tool_result
from django_ag_ui.agent.types.client_prompt import ClientPrompt
from django_ag_ui.constants import CLIENT_FILES_KEY, CLIENT_METADATA_KEY

_Sent = tuple[UserPromptPart, ClientPrompt]


def with_prompts_ahead(history: Sequence[ModelMessage], name: str) -> list[ModelMessage] | None:
    """``history`` up to ``name``, ``None`` if it is unrecorded or a summary may tell more."""
    for index, message in enumerate(history):
        sent = _sent(message)
        at = next((i for i, (_, held) in enumerate(sent) if held.id == name), None)
        if at is None:
            continue
        ahead = _ahead(message, sent, at)
        kept = [*history[:index], *ahead]
        if _may_tell_more([*history[:index], message]):
            return None
        return keep_capability_revocations(history, kept, index=len(kept), deferred_ids=None)
    return None


def _sent(message: ModelMessage) -> list[_Sent]:
    if not isinstance(message, ModelRequest) or ClientPrompt.KEY not in (message.metadata or {}):
        return []
    return [(part, held) for part, held in client_prompts_of(message) if held is not None]


def _may_tell_more(history: Sequence[ModelMessage]) -> bool:
    """An answer after a summary shows it covers nothing later: a compaction keeps the end."""
    for message in reversed(history):
        if isinstance(message, ModelResponse):
            return False
        if any(isinstance(part, CompactionPart) for part in message.parts):
            return True
    return False


def _ahead(message: ModelMessage, sent: Sequence[_Sent], at: int) -> list[ModelMessage]:
    """What stays of the request: the prompts ahead, or its tool results, as upstream cuts."""
    if not at:
        results: list[ModelRequestPart] = [part for part in message.parts if is_tool_result(part)]
        return [ModelRequest(parts=results)] if results else []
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
    return [one]


__all__ = ["with_prompts_ahead"]
