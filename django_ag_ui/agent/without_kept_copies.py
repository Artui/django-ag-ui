from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from pydantic_ai.messages import ModelMessage, ModelRequest

from django_ag_ui.agent.is_kept_copy import is_kept_copy


def without_kept_copies(messages: Sequence[ModelMessage]) -> list[ModelMessage]:
    """``messages`` without the copies a compaction made of the user messages it summarized."""
    kept: list[ModelMessage] = []
    for message in messages:
        if not isinstance(message, ModelRequest) or not any(map(is_kept_copy, message.parts)):
            kept.append(message)
        elif parts := [part for part in message.parts if not is_kept_copy(part)]:
            kept.append(replace(message, parts=parts))
    return kept


__all__ = ["without_kept_copies"]
