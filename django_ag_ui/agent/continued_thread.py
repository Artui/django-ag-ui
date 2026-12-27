from __future__ import annotations

from collections.abc import Sequence

from ag_ui.core import Message, UserMessage
from pydantic_ai.messages import ModelMessage

from django_ag_ui.agent.thread_prompts_of import thread_prompts_of
from django_ag_ui.agent.types.continued_thread import ContinuedThread
from django_ag_ui.agent.types.thread_prompt import ThreadPrompt


def continued_thread(
    history: Sequence[ModelMessage] | None,
    posted: Sequence[Message],
    new_turn: Sequence[Message],
    *,
    answers: bool = False,
) -> ContinuedThread | None:
    thread = _continued(history, posted, new_turn, answers=answers)
    names = [prompt.id for prompt in (*thread.before, *thread.sent)] if thread else []
    # The list tells its prompts by id, so a client that gives one twice gets no list.
    return thread if len(names) == len(set(names)) else None


def _continued(
    history: Sequence[ModelMessage] | None,
    posted: Sequence[Message],
    new_turn: Sequence[Message],
    *,
    answers: bool,
) -> ContinuedThread | None:
    if history is None:
        return ContinuedThread([], _by_turn(posted))
    listed = thread_prompts_of(history)
    if listed is None:
        return None
    new = [ThreadPrompt.of(message) for message in new_turn if isinstance(message, UserMessage)]
    held = {prompt.id: prompt for prompt in listed}
    if answers:
        edited = {one.id: one for one in new}
        before = [edited.get(prompt.id, prompt).in_turn(prompt.turn) for prompt in listed]
        turn = 1 + max((prompt.turn for prompt in before), default=0)
        sent = [one.in_turn(turn) for one in new if one.id not in held]
        return ContinuedThread(before, sent, listed)
    # Sent again as it was, ahead of another prompt, one keeps its place and cuts nothing.
    again = {one.id for one in new[:-1] if one.id in held and one != held[one.id].in_turn(0)}
    again |= {one.id for one in new[-1:]}
    cut = next((at for at, prompt in enumerate(listed) if prompt.id in again), len(listed))
    before = listed[:cut]
    names = {prompt.id for prompt in before}
    turn = 1 + max((prompt.turn for prompt in before), default=0)
    sent = [one.in_turn(turn) for one in new if one.id not in names]
    return ContinuedThread(before, sent, listed)


def _by_turn(posted: Sequence[Message]) -> list[ThreadPrompt]:
    listed: list[ThreadPrompt] = []
    turn = 0
    for at, message in enumerate(posted):
        if isinstance(message, UserMessage):
            turn += at > 0 and not isinstance(posted[at - 1], UserMessage)
            listed.append(ThreadPrompt.of(message, turn))
    return listed


__all__ = ["continued_thread"]
