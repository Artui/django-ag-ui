from __future__ import annotations

from collections.abc import Iterator, Sequence

from ag_ui.core import AssistantMessage, Message, ToolMessage, UserMessage
from pydantic_ai.messages import (
    CompactionPart,
    ModelMessage,
    ModelRequest,
    RetryPromptPart,  # ty: ignore[deprecated]
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.ui._utils import get_ui_message_id

_Name = tuple[str, str]


def unsaved_since(history: Sequence[ModelMessage], row: Sequence[Message]) -> int | None:
    """Where a compacted ``history`` turns to runs ``row`` holds nothing of, or ``None``."""
    if not any(
        isinstance(part, CompactionPart)
        for message in history
        if isinstance(message, ModelRequest)
        for part in message.parts
    ):
        return None
    held = {name for message in row for name in _row_names(message)}
    since = len(history)
    while since and (run_id := history[since - 1].run_id) is not None:
        run = [message for message in history if message.run_id == run_id]
        names = {name for m in run for name in _names(m)} or {t for m in run for t in _texts(m)}
        if not names or names & held:
            break
        while since and history[since - 1].run_id == run_id:
            since -= 1
    return since if since < len(history) else None


def _names(message: ModelMessage) -> Iterator[_Name]:
    """What names ``message`` in a row whatever it says: its prompt's id, its calls, its results."""
    for part in message.parts:
        if isinstance(part, UserPromptPart):
            if (prompt := get_ui_message_id(message)) is not None:
                yield "prompt", prompt
        elif isinstance(part, ToolCallPart):
            yield "call", part.tool_call_id
        elif isinstance(part, ToolReturnPart) or (
            isinstance(part, RetryPromptPart) and part.tool_name is not None  # ty: ignore[deprecated]
        ):
            yield "result", part.tool_call_id


def _texts(message: ModelMessage) -> Iterator[_Name]:
    """What ``message`` says, for a run nothing names: two answers can read the same."""
    for part in message.parts:
        if isinstance(part, TextPart):
            yield "text", part.content


def _row_names(message: Message) -> Iterator[_Name]:
    if isinstance(message, UserMessage):
        yield "prompt", message.id
    elif isinstance(message, ToolMessage):
        yield "result", message.tool_call_id
    elif isinstance(message, AssistantMessage):
        yield from (("call", call.id) for call in message.tool_calls or ())
        yield "text", message.content or ""


__all__ = ["unsaved_since"]
