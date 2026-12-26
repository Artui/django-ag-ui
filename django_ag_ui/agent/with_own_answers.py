from __future__ import annotations

from collections.abc import Sequence
from itertools import takewhile

from ag_ui.core import Message, UserMessage

from django_ag_ui.agent.types.thread_prompt import ThreadPrompt


def with_own_answers(
    messages: Sequence[Message],
    listed: Sequence[ThreadPrompt],
    resumed: Sequence[ThreadPrompt],
    stored: Sequence[Message],
) -> list[Message]:
    """An answer goes after its turn's last prompt here: a compaction can fold the last one away."""
    prompts = {prompt.id: prompt for prompt in listed}
    held = {message.id for message in messages}
    folded = prompts.keys() - held
    ends = {prompt.turn: prompt.id for prompt in resumed if prompt.id not in folded}
    answers = {
        message.id: _answer(stored[at:])
        for at, message in enumerate(stored, 1)
        if message.id in prompts
        and isinstance(message, UserMessage)
        and prompts[message.id].likeness(message)[0]
    }
    starts = [at for at, message in enumerate(messages) if message.id in prompts]
    if not starts:
        return list(messages)
    out = list(messages[: starts[0]])
    if len(ends) > 1:
        out = out[: len(out) - len(_answerless(out))]
    for start, stop in zip(starts, [*starts[1:], len(messages)], strict=True):
        prompt, after = messages[start], list(messages[start + 1 : stop])
        out.append(prompt)
        if ends[prompts[prompt.id].turn] == prompt.id:
            if not _answer(after):
                out += [m for m in answers.get(prompt.id, []) if m.id not in held]
        else:
            after = after[len(_answer(after)) :]
        out += after
    return out


def _answer(messages: Sequence[Message]) -> list[Message]:
    return list(takewhile(lambda message: not isinstance(message, UserMessage), messages))


def _answerless(messages: Sequence[Message]) -> list[Message]:
    """The last prompts of ``messages``: another branch sent them with its copy of the next one."""
    return list(takewhile(lambda message: isinstance(message, UserMessage), reversed(messages)))


__all__ = ["with_own_answers"]
