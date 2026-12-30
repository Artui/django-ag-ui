from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ag_ui.core import Message, UserMessage
from pydantic_ai.messages import ModelMessage

from django_ag_ui.agent.client_prompts_of import client_prompts_of
from django_ag_ui.agent.continued_history import continued_history
from django_ag_ui.agent.held_by import held_by
from django_ag_ui.agent.is_compacted import is_compacted
from django_ag_ui.agent.outcome_agui_adapter import OutcomeAGUIAdapter
from django_ag_ui.agent.thread_prompts_of import thread_prompts_of
from django_ag_ui.agent.types.client_prompt import ClientPrompt

_TOLD_BY_ID = frozenset({"prompt", "call", "result"})


def compacted_away_turn(
    message_history: list[Any] | None,
    source_messages: Sequence[Message] | None,
    run_messages: list[Message],
    *,
    preserve_file_data: bool = False,
) -> str | None:
    """Why a new turn is refused: it edits a prompt that its history lost and has no record of."""
    if message_history is None or not source_messages:
        return None
    held = {m.id: at for at, m in enumerate(source_messages) if isinstance(m, UserMessage)}
    files = preserve_file_data
    dumped = OutcomeAGUIAdapter.dump_messages(message_history, preserve_file_data=files)
    seen = {message.id for message in dumped}
    _, new_turn = continued_history(message_history, run_messages, preserve_file_data=files)
    recorded = [m for m in message_history if ClientPrompt.KEY in (m.metadata or {})]
    seen |= {sent.id for m in recorded for _, sent in client_prompts_of(m) if sent}
    seen |= {prompt.id for prompt in thread_prompts_of(message_history) or ()}
    for message in new_turn:
        if message.id not in held or message.id in seen:
            continue
        if not _is_later(held[message.id], source_messages, message_history):
            lost = "was compacted out of" if is_compacted(message_history) else "is not named in"
            return (
                f"Message {message.id} {lost} the history this run resumes,"
                " so it can no longer be edited or regenerated."
            )
    return None


def _is_later(at: int, row: Sequence[Message], history: Sequence[ModelMessage]) -> bool:
    """Whether ``row`` stores the prompt ``at`` after the run that ``history`` ends on."""
    told = history
    if compacted := is_compacted(history):
        told = [message for message in history if message.run_id == history[-1].run_id]
    if held_by(told, row[at:]):
        return False
    if held_by(told, row[:at]) & _TOLD_BY_ID:
        return True
    unanswered = all(isinstance(message, UserMessage) for message in row[at:])
    return unanswered and not compacted


__all__ = ["compacted_away_turn"]
