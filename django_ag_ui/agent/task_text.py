from __future__ import annotations

from typing import Any

TASK_TEXT_LIMIT = 8000


def task_text(key: str, text: str) -> dict[str, Any]:
    """``{key: text}`` for a task step, cut to ``TASK_TEXT_LIMIT`` with ``truncated`` if it was."""
    if len(text) <= TASK_TEXT_LIMIT:
        return {key: text}
    return {key: text[:TASK_TEXT_LIMIT], "truncated": True}


__all__ = ["TASK_TEXT_LIMIT", "task_text"]
