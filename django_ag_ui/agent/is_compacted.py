from __future__ import annotations

from collections.abc import Sequence

from pydantic_ai.messages import CompactionPart, ModelMessage, ModelRequest


def is_compacted(history: Sequence[ModelMessage]) -> bool:
    """Whether a strategy replaced messages of ``history``; a provider's own is in a response."""
    return any(
        isinstance(part, CompactionPart)
        for message in history
        if isinstance(message, ModelRequest)
        for part in message.parts
    )


__all__ = ["is_compacted"]
