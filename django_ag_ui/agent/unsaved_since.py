from __future__ import annotations

from collections.abc import Iterator, Sequence

from ag_ui.core import AssistantMessage, Message, ReasoningMessage, ToolMessage, UserMessage
from pydantic_ai.messages import (
    CompactionPart,
    ModelMessage,
    ModelRequest,
    UserPromptPart,
)
from pydantic_ai.ui._utils import get_ui_message_id

from django_ag_ui.agent.outcome_agui_adapter import OutcomeAGUIAdapter

_Name = tuple[str, str]
_CALLS = frozenset({"call", "result"})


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
        dumped = [name for m in OutcomeAGUIAdapter.dump_messages(run) for name in _row_names(m)]
        names = _prompt_ids(run) | {name for name in dumped if name[0] in _CALLS}
        for kind in ("text", "thought"):
            names = names or {name for name in dumped if name[0] == kind}
        if names & held:
            return since if since < len(history) else None
        while since and history[since - 1].run_id == run_id:
            since -= 1
    return since


def _prompt_ids(run: Sequence[ModelMessage]) -> set[_Name]:
    """The ids the client gave the prompts of ``run``: a dump makes one up where there is none."""
    return {
        ("prompt", prompt)
        for message in run
        if any(isinstance(part, UserPromptPart) for part in message.parts)
        and (prompt := get_ui_message_id(message)) is not None
    }


def _row_names(message: Message) -> Iterator[_Name]:
    """What tells ``message`` in a row; its text comes last, as two answers can read the same."""
    if isinstance(message, UserMessage):
        yield "prompt", message.id
    elif isinstance(message, ToolMessage):
        yield "result", message.tool_call_id
    elif isinstance(message, ReasoningMessage) and message.content:
        yield "thought", message.content
    elif isinstance(message, AssistantMessage):
        yield from (("call", call.id) for call in message.tool_calls or ())
        if message.content:
            yield "text", message.content


__all__ = ["unsaved_since"]
