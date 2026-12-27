from __future__ import annotations

from collections.abc import Sequence
from uuid import uuid4

from ag_ui.core import Message

from django_ag_ui.agent.types.sent_prompt import SentPrompt


def under_sent_ids(dumped: Sequence[Message]) -> list[Message]:
    """``dumped``, each recorded prompt under its own id, which only its latest copy holds."""
    latest = {
        mark.prompt.id: at
        for at, message in enumerate(dumped)
        if (mark := SentPrompt.of(message)) and mark.prompt and mark.prompt.id
    }
    out: list[Message] = []
    for at, message in enumerate(dumped):
        mark = SentPrompt.of(message)
        name = mark.prompt.id if mark and mark.prompt else ""
        if name and latest[name] == at:
            out.append(message.model_copy(update={"id": name}))
        elif mark and (name or message.id in latest):
            out.append(message.model_copy(update={"id": str(uuid4())}))
        else:
            out.append(message)
    return out


__all__ = ["under_sent_ids"]
