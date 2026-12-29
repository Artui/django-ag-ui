from __future__ import annotations

from collections.abc import Collection, Sequence
from uuid import uuid4

from ag_ui.core import Message, ToolMessage, UserMessage

from django_ag_ui.agent.as_sent_again import as_sent_again
from django_ag_ui.agent.calls_of import calls_of
from django_ag_ui.agent.reads_alike import reads_alike
from django_ag_ui.agent.unanswered_calls import unanswered_calls
from django_ag_ui.agent.without_calls import without_calls


def with_new_turn(
    thread: Sequence[Message], turn: Sequence[Message], *, waiting: Collection[str], resumes: bool
) -> tuple[list[Message], list[Message]]:
    """The part of a settled ``thread`` a run goes on from, and what its new ``turn`` adds."""
    kept, turn = [*thread], [*turn]
    asked = (at for at, m in enumerate(thread, 1) if isinstance(m, UserMessage))
    unanswered = unanswered_calls(thread[max(asked, default=0) :])
    last = next(iter(_answering(turn, unanswered_calls(kept))[-1:]), None)
    if isinstance(last, UserMessage):
        kept = _up_to(kept, {last.id})
    open_calls = unanswered_calls(kept)
    made = {call.id for message in thread for call in calls_of(message)}
    stray = {m.tool_call_id for m in thread if isinstance(m, ToolMessage)} - made
    stray -= {m.tool_call_id for m in kept if isinstance(m, ToolMessage)}
    turn = _answering(turn, open_calls | stray)
    answered = {m.tool_call_id for m in turn if isinstance(m, ToolMessage)} - stray
    if not answered and not (resumes and open_calls.intersection(waiting)):
        held = {m.id: m for m in kept if isinstance(m, UserMessage)}
        kept = _up_to(kept, {m.id for m in turn if m.id in held and not reads_alike(m, held[m.id])})
    held = {message.id for message in kept}
    asked = {m.id for m in kept if isinstance(m, UserMessage)}
    again = {m.id: m for m in turn if isinstance(m, UserMessage) and m.id in asked}
    kept = as_sent_again(without_calls(kept, unanswered - answered - {*waiting}), again)
    new = [m for m in turn if m.id not in again]
    stored = {m.id for m in thread}
    added = [m for m in new if m.id not in stored or isinstance(m, UserMessage | ToolMessage)]
    prompts = {m.id for m in added if isinstance(m, UserMessage)}
    kept = [_renamed(m) if m.id in prompts else m for m in kept]
    return kept, [_renamed(m) if m.id in held - prompts else m for m in added]


def _answering(turn: Sequence[Message], calls: Collection[str]) -> list[Message]:
    """``turn`` without the results that answer none of ``calls``."""
    return [m for m in turn if not isinstance(m, ToolMessage) or m.tool_call_id in calls]


def _renamed(message: Message) -> Message:
    return message.model_copy(update={"id": str(uuid4())})


def _up_to(thread: Sequence[Message], prompts: Collection[str]) -> list[Message]:
    """``thread`` ahead of the first of ``prompts`` it holds, or all of it."""
    ids = [message.id if isinstance(message, UserMessage) else None for message in thread]
    at = next((at for at, name in enumerate(ids) if name in prompts), len(thread))
    return [*thread[:at]]


__all__ = ["with_new_turn"]
