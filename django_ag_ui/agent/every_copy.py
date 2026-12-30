from __future__ import annotations

from collections.abc import Sequence

from ag_ui.core import Message

from django_ag_ui.agent.types.sent_prompt import SentPrompt


def every_copy(dumped: Sequence[Message]) -> list[tuple[Message, bool]]:
    """Each message of ``dumped``, a prompt under the id it was posted by, and if a client did."""
    out: list[tuple[Message, bool]] = []
    for message in dumped:
        mark = SentPrompt.of(message)
        if mark is None:
            out.append((message, False))
        elif mark.prompt is not None:
            held = {k: v for k, v in (message.metadata or {}).items() if k != SentPrompt.KEY}
            update = {"id": mark.prompt.id or message.id, "metadata": held or None}
            out.append((message.model_copy(update=update), bool(mark.prompt.id)))
    return out


__all__ = ["every_copy"]
