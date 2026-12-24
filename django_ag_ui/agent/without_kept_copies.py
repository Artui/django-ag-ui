from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace

from pydantic_ai.messages import ModelMessage, ModelRequest, ModelRequestPart, UserPromptPart

# What pydantic-ai-harness writes on the user messages a compaction keeps as copies.
_KEPT_COPY = "pydantic-ai-harness.compaction.kept-user-message."


def without_kept_copies(messages: Sequence[ModelMessage]) -> list[ModelMessage]:
    """``messages`` without the copies a compaction made of the user messages it summarized."""
    kept: list[ModelMessage] = []
    for message in messages:
        if not isinstance(message, ModelRequest) or not any(map(_is_kept_copy, message.parts)):
            kept.append(message)
        elif parts := [part for part in message.parts if not _is_kept_copy(part)]:
            kept.append(replace(message, parts=parts))
    return kept


def _is_kept_copy(part: ModelRequestPart) -> bool:
    if not isinstance(part, UserPromptPart) or isinstance(part.content, str):
        return False
    marks = [getattr(item, "metadata", None) for item in part.content]
    return any(
        str(key).startswith(_KEPT_COPY)
        for mark in marks
        for key in (mark if isinstance(mark, Mapping) else [mark])
    )


__all__ = ["without_kept_copies"]
