from __future__ import annotations

from collections.abc import Collection, Sequence

from ag_ui.core import Message

from django_ag_ui.agent.types.sent_prompt import SentPrompt


def with_sent_prompts(messages: Sequence[Message], *, posted: Collection[str]) -> list[Message]:
    """``messages``, each recorded prompt once and not if ``posted`` again, none by the server."""
    marks = [SentPrompt.of(message) for message in messages]
    told = {m.id for m, mark in zip(messages, marks, strict=True) if mark is None} | set(posted)
    out: list[Message] = []
    for message, mark in reversed(list(zip(messages, marks, strict=True))):
        if mark is None:
            out.append(message)
            continue
        name = mark.prompt.id if mark.prompt else None
        if name is None or name in told:
            continue
        if name:
            told.add(name)
        metadata = {k: v for k, v in (message.metadata or {}).items() if k != SentPrompt.KEY}
        update = {"id": name or message.id, "metadata": metadata or None}
        out.append(message.model_copy(update=update))
    return out[::-1]


__all__ = ["with_sent_prompts"]
