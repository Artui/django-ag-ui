from __future__ import annotations

from collections.abc import Sequence

from ag_ui.core import Message

from django_ag_ui.constants import NAMED_BY_SERVER_FIELD


def unshown_ids(stored: Sequence[Message], posted: Sequence[Message]) -> set[str]:
    """The ``stored`` messages the server named that ``posted`` lacks: no client dropped them."""
    held = {message.id for message in posted}
    named = {m.id for m in stored if (m.metadata or {}).get(NAMED_BY_SERVER_FIELD) is True}
    return named - held


__all__ = ["unshown_ids"]
