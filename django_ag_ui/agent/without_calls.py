from __future__ import annotations

from collections.abc import Collection, Sequence

from ag_ui.core import Message

from django_ag_ui.agent.calls_of import calls_of


def without_calls(thread: Sequence[Message], dropped: Collection[str]) -> list[Message]:
    """``thread`` less the calls ``dropped``, and less each answer that this leaves empty."""
    kept: list[Message] = []
    for message in thread:
        calls = calls_of(message)
        left = [call for call in calls if call.id not in dropped]
        if len(left) == len(calls):
            kept.append(message)
        elif left or message.content:
            kept.append(message.model_copy(update={"tool_calls": left or None}))
    return kept


__all__ = ["without_calls"]
