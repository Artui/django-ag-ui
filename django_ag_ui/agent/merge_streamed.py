from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import uuid4

from ag_ui.core import ActivityMessage, AssistantMessage, Message, ReasoningMessage, ToolMessage

from django_ag_ui.agent.view_stamp import view_stamp


def merge_streamed(dumped: Sequence[Message], streamed: Sequence[Message]) -> list[Message]:
    """``dumped`` with what a compaction cut of ``streamed``, all of it in streamed order."""
    pairs = _paired_by_key(dumped, streamed)
    places, told = _placed_texts(dumped, streamed)
    held = {*pairs.values()} | {i for i in told if not _calls(streamed[i])}
    out: list[Message] = []
    waiting: list[Message] = []
    start = 0
    for index, message in enumerate(dumped):
        at = pairs.get(index, places.get(index, -1))
        if at < start:
            (waiting if isinstance(message, ReasoningMessage) else out).append(message)
            continue
        out += [_cut(streamed[i], i in told) for i in range(start, at) if i not in held]
        out += waiting
        waiting = []
        exact = index in pairs or _flat(streamed[at]) == _flat(message)
        out.append(_as_streamed(message, streamed[at]) if exact else message)
        start = at + (at in held)
    out += [_cut(streamed[i], i in told) for i in range(start, len(streamed)) if i not in held]
    return [*out, *waiting]


def _as_streamed(message: Message, streamed: Message) -> Message:
    """The dumped ``message`` under its streamed id, with what the client saw and it has lost."""
    update: dict[str, Any] = {"id": streamed.id or message.id}
    if isinstance(streamed, ActivityMessage) or (_calls(streamed) and not message.content):
        update["content"] = streamed.content
    return message.model_copy(update=update)


def _cut(streamed: Message, told: bool) -> Message:
    """A streamed message the dump lacks, or only its calls where the dump has their text."""
    if told:
        return streamed.model_copy(update={"id": str(uuid4()), "content": None})
    return streamed.model_copy(update={"id": streamed.id or str(uuid4())})


def _paired_by_key(dumped: Sequence[Message], streamed: Sequence[Message]) -> dict[int, int]:
    """Which streamed message each dumped one is, the last first: a compaction keeps the newest."""
    known: dict[object, list[int]] = {}
    for index, message in enumerate(streamed):
        if (key := _key(message)) is not None:
            known.setdefault(key, []).append(index)
    pairs = {}
    for index in range(len(dumped) - 1, -1, -1):
        if found := known.get(_key(dumped[index])):
            pairs[index] = found.pop()
    return pairs


def _key(message: Message) -> object | None:
    """What a streamed message and its dumped copy share; an answer has only its text."""
    if isinstance(message, ReasoningMessage):
        return "reasoning", _flat(message)
    if isinstance(message, ToolMessage):
        return "tool", message.tool_call_id
    if isinstance(message, ActivityMessage):
        stamp = view_stamp(message.activity_type, message.content)
        content = {key: value for key, value in message.content.items() if key not in stamp}
        return "activity", message.activity_type, repr(content)
    if calls := _calls(message):
        return "calls", tuple(calls)
    return None


def _placed_texts(
    dumped: Sequence[Message], streamed: Sequence[Message]
) -> tuple[dict[int, int], set[int]]:
    """Where each dumped answer streamed, and the streamed ones the dump has the text of."""
    said = [(i, _flat(m)) for i, m in enumerate(streamed) if isinstance(m, AssistantMessage)]
    texts = [(i, _flat(m)) for i, m in enumerate(dumped) if isinstance(m, AssistantMessage)]
    said, texts = [pair for pair in said if pair[1]], [pair for pair in texts if pair[1]]
    places: dict[int, int] = {}
    told: set[int] = set()
    while said and texts:
        (at, one), (index, other) = said.pop(), texts.pop()
        if one != other and any(other == earlier for _, earlier in said):
            texts.append((index, other))
        elif one.endswith(other) or other.endswith(one):
            places[index] = at
            told.add(at)
            if len(one) > len(other):
                said.append((at, one.removesuffix(other)))
            elif len(other) > len(one):
                texts.append((index, other.removesuffix(one)))
        else:
            said.append((at, one))
    return places, told


def _calls(message: Message) -> list[str]:
    if not isinstance(message, AssistantMessage):
        return []
    return [call.id for call in message.tool_calls or ()]


def _flat(message: Message) -> str:
    """The text of ``message`` without the newlines a dump and a stream place differently."""
    return message.content.replace("\n", "") if isinstance(message.content, str) else ""


__all__ = ["merge_streamed"]
