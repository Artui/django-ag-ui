from __future__ import annotations

from collections.abc import Collection, Sequence

from ag_ui.core import Message, UserMessage

from django_ag_ui.agent.reply_of import reply_of


def without_repeated_answers(
    messages: Sequence[Message],
    run: Sequence[Message],
    stored: Sequence[Message],
    prompts: Collection[str],
) -> list[Message]:
    """An answer that ``stored`` holds goes where ``run`` did not say it after the same prompt."""
    held = {message.id for message in stored}
    known = [reply_of(message) for message in messages if message.id in held]
    said = [(at, reply_of(message)) for message, at in _by_prompt(run, prompts)]
    out: list[Message] = []
    for message, asked in _by_prompt(messages, prompts):
        reply = reply_of(message)
        if reply is not None and message.id not in held and reply in known:
            told = [reply_of(one) for one, at in _by_prompt(out, prompts) if at == asked]
            found = [at for at, one in said if one == reply]
            if None not in found and found.count(asked) <= told.count(reply):
                continue
        out.append(message)
    return out


def _by_prompt(
    messages: Sequence[Message], prompts: Collection[str]
) -> list[tuple[Message, str | None]]:
    out: list[tuple[Message, str | None]] = []
    asked: str | None = None
    for message in messages:
        if isinstance(message, UserMessage) and message.id in prompts:
            asked = message.id
        out.append((message, asked))
    return out


__all__ = ["without_repeated_answers"]
