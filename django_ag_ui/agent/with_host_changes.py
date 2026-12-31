from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace

from ag_ui.core import AssistantMessage, Message, UserMessage
from pydantic_ai.messages import (
    BaseToolCallPart,
    BinaryContent,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ModelResponsePart,
    TextPart,
    ThinkingPart,
    UserPromptPart,
)

from django_ag_ui.agent.client_prompts_of import client_prompts_of
from django_ag_ui.agent.is_kept_copy import is_kept_copy
from django_ag_ui.agent.is_summary import is_summary
from django_ag_ui.agent.types.client_prompt import ClientPrompt
from django_ag_ui.agent.with_client_marks import with_client_marks
from django_ag_ui.persistence.message_digest import message_digest
from django_ag_ui.persistence.types.host_change import HostChange


def with_host_changes(
    history: Sequence[ModelMessage],
    changes: Sequence[HostChange],
    row: Sequence[Message],
    load: Callable[[Message], UserPromptPart | None],
) -> tuple[list[ModelMessage], bool]:
    """``history`` as ``changes`` left its texts, and whether it may still tell of an old one."""
    said = {message.id: message for message in row}
    told = max((at for at, m in enumerate(history) if any(map(is_summary, m.parts))), default=-1)
    turns: list[str | None] = []
    turn = None
    nameless = False
    for message in history:
        if isinstance(message, ModelRequest):
            names = [held.id for _, held in client_prompts_of(message) if held]
            nameless = nameless or "" in names
            turn = next((name for name in reversed(names) if name), turn)
        turns.append(turn)
    out: list[ModelMessage | None] = [*history]
    left = {change.id: change for change in changes}
    changed = {*left}
    for at, message in enumerate(history):
        if not isinstance(message, ModelRequest):
            continue
        named = {held.id for _, held in client_prompts_of(message) if held} & changed
        if named:
            texts = {name: load(said[name]) if name in said else None for name in named}
            out[at] = _reworded_request(message, texts)
            whole = at > told and not any(map(is_kept_copy, message.parts))
            left = {name: one for name, one in left.items() if not whole or name not in named}
    answers = [change for change in left.values() if change.was[0].startswith("a")]
    kept = _said_in_turns(row)
    for change in reversed(answers):
        places = [
            at
            for at, m in enumerate(out)
            if isinstance(m, ModelResponse)
            and (turns[at] == change.after or kept.isdisjoint((turns[at], w) for w in change.was))
        ]
        places.sort(key=lambda at: (turns[at] == change.after, at), reverse=True)
        for at in places:
            message = out[at]
            assert isinstance(message, ModelResponse)
            if (span := _span(message, change)) is not None:
                held = said.get(change.id)
                text = held.content if isinstance(held, AssistantMessage) else None
                out[at] = _reworded_response(message, span, text)
                if at > told:
                    del left[change.id]
                break
    seen = {*turns}
    unsure = any(
        told >= 0 or (one.after in seen if one.was[0].startswith("a") else nameless)
        for one in left.values()
    )
    return [message for message in out if message is not None], unsure


def _said_in_turns(row: Sequence[Message]) -> set[tuple[str | None, str | None]]:
    """The prompt and text of each message: a turn that still says a text did not lose it."""
    turn = None
    said = set[tuple[str | None, str | None]]()
    for message in row:
        turn = message.id if isinstance(message, UserMessage) else turn
        said.add((turn, message_digest(message)))
    return said


def _reworded_request(
    message: ModelRequest, texts: dict[str, UserPromptPart | None]
) -> ModelRequest | None:
    pairs = {id(part): held for part, held in client_prompts_of(message)}
    parts, held = [], []
    for part in message.parts:
        prompt = pairs.get(id(part))
        if prompt is not None and prompt.id in texts and isinstance(part, UserPromptPart):
            text = texts[prompt.id]
            if text is None:
                continue
            part = replace(part, content=_with_files_of(part, text))
            prompt = replace(prompt, text=ClientPrompt.of(part).text)
        parts.append(part)
        if prompt is not None:
            held.append(prompt)
    return with_client_marks(message, parts, held) if parts else None


def _with_files_of(part: UserPromptPart, text: UserPromptPart) -> object:
    """What ``text`` says, with the inline files of ``part`` where the row holds none."""
    said = [text.content] if isinstance(text.content, str) else text.content
    files = [one for one in part.content if isinstance(one, BinaryContent)]
    if not files or any(isinstance(one, BinaryContent) for one in said):
        return text.content
    return [*said, *files]


def _span(message: ModelResponse, change: HostChange) -> range | None:
    """The texts of ``message`` that a run stored as the answer, one or several joined."""
    texts = [at for at, part in enumerate(message.parts) if isinstance(part, TextPart)]
    for first in range(len(texts)):
        for end in range(len(texts), first, -1):
            joined = "".join(getattr(message.parts[at], "content", "") for at in texts[first:end])
            if message_digest(AssistantMessage(id="", content=joined)) in change.was:
                return range(texts[first], texts[end - 1] + 1)
    return None


def _reworded_response(
    message: ModelResponse, span: range, text: str | None
) -> ModelResponse | None:
    """``message`` saying ``text``; its reasoning stays only where a call it led to does."""
    parts: list[ModelResponsePart] = []
    for at, part in enumerate(message.parts):
        if at == span.start and text:
            parts.append(TextPart(text))
        elif at not in span or not isinstance(part, TextPart):
            parts.append(part)
    if not any(isinstance(part, BaseToolCallPart) for part in parts):
        parts = [part for part in parts if not isinstance(part, ThinkingPart)]
    return replace(message, parts=parts) if parts else None


__all__ = ["with_host_changes"]
