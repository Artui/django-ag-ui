from __future__ import annotations

from collections.abc import Mapping

from pydantic_ai.messages import ModelRequestPart, UserPromptPart

# What pydantic-ai-harness writes on the user messages a compaction keeps as copies.
_KEPT_COPY = "pydantic-ai-harness.compaction.kept-user-message."


def is_kept_copy(part: ModelRequestPart) -> bool:
    """Whether ``part`` is the copy a compaction made of a user message it summarized."""
    if not isinstance(part, UserPromptPart) or isinstance(part.content, str):
        return False
    marks = [getattr(item, "metadata", None) for item in part.content]
    return any(
        str(key).startswith(_KEPT_COPY)
        for mark in marks
        for key in (mark if isinstance(mark, Mapping) else [mark])
    )


__all__ = ["is_kept_copy"]
