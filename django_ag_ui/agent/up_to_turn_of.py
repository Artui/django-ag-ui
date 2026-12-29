from __future__ import annotations

from collections.abc import Collection, Sequence

from ag_ui.core import Message, ToolMessage, UserMessage

from django_ag_ui.agent.message_key import message_key


def up_to_turn_of(
    row: Sequence[Message], made: Sequence[Message], asked: Collection[str]
) -> list[Message]:
    """``row`` to the end of the last turn of ``made``, or to an answer to a call in ``asked``."""
    ids, keys = {m.id for m in made}, {message_key(m) for m in made[-1:]}
    at = max((n for n, m in enumerate(row, 1) if m.id in ids), default=0)
    at = at or max((n for n, m in enumerate(row, 1) if message_key(m) in keys), default=len(row))
    end = (
        n
        for n, m in enumerate(row[at:], at)
        if isinstance(m, UserMessage) or (isinstance(m, ToolMessage) and m.tool_call_id in asked)
    )
    return [*row[: next(end, len(row))]]


__all__ = ["up_to_turn_of"]
