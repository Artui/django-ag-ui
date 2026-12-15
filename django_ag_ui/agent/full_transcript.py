from __future__ import annotations

from collections.abc import Collection, Sequence

from ag_ui.core import Message, UserMessage

from django_ag_ui.agent.is_sent_by_tool import is_sent_by_tool


def full_transcript(
    kept: Sequence[Message], row: Sequence[Message], *, resubmitted: Collection[str] = ()
) -> list[Message]:
    """The row up to a resubmitted prompt, or past its last message in ``kept`` and a tool's own."""
    positions = {message.id: index for index, message in enumerate(row)}
    cut = next(
        (i for i, m in enumerate(row) if isinstance(m, UserMessage) and m.id in resubmitted), None
    )
    if cut is not None:
        return list(row[:cut])
    shared = [index for index, message in enumerate(kept) if message.id in positions]
    if not shared:
        return list(kept)
    last = max(shared, key=lambda index: positions[kept[index].id])
    tail = [message for message in kept[last + 1 :] if message.id not in positions]
    end = positions[kept[last].id] + 1
    while end < len(row) and is_sent_by_tool(row[end]):
        end += 1
    return [*row[:end], *tail]


__all__ = ["full_transcript"]
