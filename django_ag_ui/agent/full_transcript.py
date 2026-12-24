from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence

from ag_ui.core import (
    ActivityMessage,
    AssistantMessage,
    Message,
    TextInputContent,
    ToolMessage,
    UserMessage,
)
from django_spec_agents.contrib.store.types.stripped_file_activity_type import (
    STRIPPED_FILE_ACTIVITY_TYPE,
)

from django_ag_ui.agent.is_sent_by_tool import is_sent_by_tool
from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE

# How pydantic-ai-harness ends a kept user message that it cut to ``keep_user_messages_max_chars``.
_SHORTENED = "[...]"


def full_transcript(
    kept: Sequence[Message],
    row: Sequence[Message],
    *,
    resubmitted: Collection[str] = (),
    unsaved: Sequence[Message] | None = None,
    named: Collection[str] = (),
    answered: Collection[str] = (),
) -> list[Message]:
    """The row to a resubmitted prompt, an ``answered`` call or its last ``kept``, or all of it."""
    positions = {message.id: index for index, message in enumerate(row)}
    cut = next(
        (i for i, m in enumerate(row) if isinstance(m, UserMessage) and m.id in resubmitted), None
    )
    if cut is not None:
        return [message for message in row[:cut] if not _answers(message, answered)]
    past = _past_calls(row, answered)
    if unsaved is not None:
        added = _added([*kept, *unsaved], row, positions, named)
        return [*(row[:past] if past and not added else row), *added]
    shared = [index for index, message in enumerate(kept) if message.id in positions]
    last = max(shared, key=lambda index: positions[kept[index].id], default=-1)
    end = positions[kept[last].id] + 1 if shared else 0
    while shared and end < len(row) and _goes_along(row[end]):
        end += 1
    told = [[text] for message in row[end:past] for _, text in _prompts(message)]
    tail = [
        message
        for message in kept[last + 1 :]
        if message.id not in positions
        and (message.id in named or [text for _, text in _prompts(message)] not in told)
    ]
    return [*row[: max(end, past)], *tail]


def _past_calls(row: Sequence[Message], answered: Collection[str]) -> int:
    """Where the run whose calls are ``answered`` ends in ``row``, or 0 when it holds none."""
    asked = [
        index
        for index, message in enumerate(row)
        if isinstance(message, AssistantMessage)
        and any(call.id in answered for call in message.tool_calls or ())
    ]
    if not asked:
        return 0
    end = asked[-1] + 1
    while end < len(row) and not _begins_a_turn(row[end], answered):
        end += 1
    return end


def _begins_a_turn(message: Message, answered: Collection[str]) -> bool:
    """Whether ``message`` is what a client posted after the ``answered`` calls were made."""
    if isinstance(message, UserMessage):
        return not _goes_along(message)
    return _answers(message, answered)


def _answers(message: Message, calls: Collection[str]) -> bool:
    return isinstance(message, ToolMessage) and message.tool_call_id in calls


def _added(
    history: Sequence[Message],
    row: Sequence[Message],
    positions: Mapping[str, int],
    named: Collection[str],
) -> list[Message]:
    """What ``row`` lacks of ``history``, where a merge can cost a prompt its ``named`` id."""
    shared = [index for index, message in enumerate(history) if message.id in positions]
    last = max(shared, default=-1)
    end = max((positions[history[index].id] for index in shared), default=-1)
    later = [text for message in row[end + 1 :] for _, text in _prompts(message)]
    held = {*positions, *(name for message in row for name, _ in _prompts(message))}
    out: list[Message] = []
    for index, message in enumerate(history):
        if message.id in held:
            continue
        if isinstance(message, UserMessage) and message.id not in named:
            if index < last:
                continue
            said = _text(message)
            stored = next((text for text in later if _is_copy(said, text)), None)
            if stored is not None:
                later.remove(stored)
                continue
        out.append(message)
    return out


def _prompts(message: Message) -> list[tuple[str, str]]:
    """The id and text of what ``message`` says as the user: a prompt, or what a tool enqueued."""
    if isinstance(message, UserMessage):
        return [(message.id, _text(message))]
    if not isinstance(message, ActivityMessage):
        return []
    if message.activity_type != ENQUEUED_MESSAGES_ACTIVITY_TYPE:
        return []
    entries = [entry for entry in message.content.get("messages") or [] if isinstance(entry, dict)]
    said = [(e.get("id"), e.get("content")) for e in entries if e.get("role") == "user"]
    return [(name, text) for name, text in said if isinstance(name, str) and isinstance(text, str)]


def _text(message: UserMessage) -> str:
    """What the prompt says, without its files; one with no text is what its files are."""
    if isinstance(message.content, str):
        return message.content
    text = "".join(part.text for part in message.content if isinstance(part, TextInputContent))
    return text or "".join(part.model_dump_json() for part in message.content)


def _is_copy(said: str, stored: str) -> bool:
    """Whether ``said`` is the ``stored`` prompt, whole or as a compaction shortened it."""
    if said == stored:
        return True
    start = said.removesuffix(_SHORTENED)
    return start not in ("", said) and stored.startswith(start)


def _goes_along(message: Message) -> bool:
    """Whether the history never holds ``message``: a tool's own, or a cleaned file's record."""
    if isinstance(message, ActivityMessage):
        return message.activity_type == STRIPPED_FILE_ACTIVITY_TYPE
    return is_sent_by_tool(message)


__all__ = ["full_transcript"]
