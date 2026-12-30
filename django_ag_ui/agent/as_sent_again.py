from __future__ import annotations

from collections.abc import Iterable, Mapping

from ag_ui.core import Message, UserMessage

from django_ag_ui.agent.reads_alike import reads_alike


def as_sent_again(thread: Iterable[Message], again: Mapping[str, UserMessage]) -> list[Message]:
    """``thread`` with each prompt sent ``again``, by id, that now says or shows another thing."""
    return [
        message if reads_alike(again.get(message.id, message), message) else again[message.id]
        for message in thread
    ]


__all__ = ["as_sent_again"]
