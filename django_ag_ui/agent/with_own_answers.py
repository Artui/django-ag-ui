from __future__ import annotations

from collections.abc import Sequence
from itertools import takewhile

from ag_ui.core import ActivityMessage, Message, UserMessage

from django_ag_ui.agent.types.thread_prompt import ThreadPrompt


def with_own_answers(
    messages: Sequence[Message],
    listed: Sequence[ThreadPrompt],
    resumed: Sequence[ThreadPrompt],
    stored: Sequence[Message],
) -> list[Message]:
    """An answer between prompts of one turn is another branch's; a missing one can be stored."""
    prompts = {prompt.id: prompt for prompt in listed}
    ends = {prompt.turn: prompt.id for prompt in resumed}
    answers = {
        message.id: _answer(stored[at:])
        for at, message in enumerate(stored, 1)
        if message.id in prompts
        and isinstance(message, UserMessage)
        and prompts[message.id].likeness(message)[0]
    }
    held = {message.id for message in messages}
    starts = [at for at, message in enumerate(messages) if message.id in prompts]
    if not starts:
        return list(messages)
    head = list(messages[: starts[0]])
    branched = any(message.id in prompts for message in stored)
    out = [] if branched and any(isinstance(m, UserMessage) for m in head) else head
    for start, stop in zip(starts, [*starts[1:], len(messages)], strict=True):
        prompt, after = messages[start], list(messages[start + 1 : stop])
        out.append(prompt)
        if ends[prompts[prompt.id].turn] == prompt.id:
            if not _answer(after):
                out += [m for m in answers.get(prompt.id, []) if m.id not in held]
        elif stop < len(messages) and any(map(_replies, after)):
            continue
        else:
            after = after[len(_answer(after)) :]
        out += after
    return out


def _answer(messages: Sequence[Message]) -> list[Message]:
    return list(takewhile(lambda message: not isinstance(message, UserMessage), messages))


def _replies(message: Message) -> bool:
    return not isinstance(message, (ActivityMessage, UserMessage))


__all__ = ["with_own_answers"]
