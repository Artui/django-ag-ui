from __future__ import annotations

from collections.abc import Sequence

from ag_ui.core import Message, UserMessage

from django_ag_ui.agent.message_key import message_key


def up_to_turn_of(row: Sequence[Message], made: Sequence[Message]) -> list[Message]:
    """``row`` to the end of the last turn that holds one of ``made``, or all of it."""
    ids, keys = {m.id for m in made}, {message_key(m) for m in made[-1:]}
    at = max((n for n, m in enumerate(row, 1) if m.id in ids), default=0)
    at = at or max((n for n, m in enumerate(row, 1) if message_key(m) in keys), default=len(row))
    end = (n for n, m in enumerate(row[at:], at) if isinstance(m, UserMessage))
    return [*row[: next(end, len(row))]]


__all__ = ["up_to_turn_of"]
