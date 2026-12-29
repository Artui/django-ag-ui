from __future__ import annotations

from collections.abc import Collection, Sequence

from ag_ui.core import AssistantMessage, Message, ToolMessage, UserMessage

from django_ag_ui.agent.types.thread_prompt import ThreadPrompt


def with_new_turn(
    thread: Sequence[Message], turn: Sequence[Message], *, waiting: Collection[str], resumes: bool
) -> tuple[list[Message], list[Message]]:
    """The part of a settled ``thread`` a run goes on from, and what its new ``turn`` adds."""
    kept, turn = [*thread], [*turn]
    unanswered = _open(thread)
    if turn and isinstance(turn[-1], UserMessage):
        kept = _up_to(kept, {turn[-1].id})
    open_calls = _open(kept)
    turn = [m for m in turn if not isinstance(m, ToolMessage) or m.tool_call_id in open_calls]
    answered = {m.tool_call_id for m in turn if isinstance(m, ToolMessage)}
    if not answered and not (resumes and open_calls.intersection(waiting)):
        held = {m.id: m for m in kept if isinstance(m, UserMessage)}
        kept = _up_to(kept, {m.id for m in turn if m.id in held and not _alike(m, held[m.id])})
    held = {message.id for message in kept}
    again = {m.id: m for m in turn if isinstance(m, UserMessage) and m.id in held}
    kept = [
        again[m.id] if m.id in again and not _alike(again[m.id], m) else m
        for m in _less_open(kept, unanswered - answered - {*waiting})
    ]
    return kept, [message for message in turn if message.id not in held]


def _up_to(thread: Sequence[Message], prompts: Collection[str]) -> list[Message]:
    """``thread`` ahead of the first of ``prompts`` it holds, or all of it."""
    ids = [message.id if isinstance(message, UserMessage) else None for message in thread]
    at = next((at for at, name in enumerate(ids) if name in prompts), len(thread))
    return [*thread[:at]]


def _alike(posted: Message, held: Message) -> bool:
    if not isinstance(posted, UserMessage) or not isinstance(held, UserMessage):
        return True
    return all(ThreadPrompt.of(posted).likeness(held))


def _open(thread: Sequence[Message]) -> set[str]:
    calls = [m.tool_calls or () for m in thread if isinstance(m, AssistantMessage)]
    done = {m.tool_call_id for m in thread if isinstance(m, ToolMessage)}
    return {call.id for made in calls for call in made} - done


def _less_open(thread: Sequence[Message], dropped: Collection[str]) -> list[Message]:
    kept: list[Message] = []
    for message in thread:
        calls = message.tool_calls if isinstance(message, AssistantMessage) else None
        left = [call for call in calls or () if call.id not in dropped]
        if len(left) == len(calls or ()):
            kept.append(message)
        elif left or message.content:
            kept.append(message.model_copy(update={"tool_calls": left or None}))
    return kept


__all__ = ["with_new_turn"]
