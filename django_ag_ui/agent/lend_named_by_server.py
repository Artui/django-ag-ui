from __future__ import annotations

from collections.abc import Sequence

from ag_ui.core import Message

from django_ag_ui.constants import NAMED_BY_SERVER_FIELD


def lend_named_by_server(messages: Sequence[Message], stored: Sequence[Message]) -> list[Message]:
    """``messages``, marked as named by the server where ``stored`` marks the id, and only there."""
    named = {m.id for m in stored if (m.metadata or {}).get(NAMED_BY_SERVER_FIELD) is True}
    lent: list[Message] = []
    for message in messages:
        metadata = dict(message.metadata or {})
        claimed = metadata.pop(NAMED_BY_SERVER_FIELD, None) is not None
        if message.id in named:
            metadata[NAMED_BY_SERVER_FIELD] = True
        if claimed or message.id in named:
            message = message.model_copy(update={"metadata": metadata or None})
        lent.append(message)
    return lent


__all__ = ["lend_named_by_server"]
