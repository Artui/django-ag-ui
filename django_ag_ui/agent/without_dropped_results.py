from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence

from ag_ui.core import Message, ToolMessage


def without_dropped_results(
    new_turn: Sequence[Message],
    *,
    pending: Collection[str],
    kept: Iterable[Message],
    row: Iterable[Message],
) -> list[Message]:
    """``new_turn`` without results the run dropped, save one ``row`` holds and ``kept`` lacks."""
    lost = _results(row) - _results(kept)
    return [
        message
        for message in new_turn
        if not isinstance(message, ToolMessage)
        or message.tool_call_id in pending
        or (message.id, message.tool_call_id) in lost
    ]


def _results(messages: Iterable[Message]) -> set[tuple[str, str]]:
    """Each result in ``messages``, by its own id and the call it is for."""
    return {(m.id, m.tool_call_id) for m in messages if isinstance(m, ToolMessage)}


__all__ = ["without_dropped_results"]
