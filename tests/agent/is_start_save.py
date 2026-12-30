from __future__ import annotations

from typing import Any


def is_start_save(conversation: Any) -> bool:
    """Whether a run saved ``conversation`` as it began, which a worker killed later has done."""
    held = [m.get("content") for m in conversation.messages if m.get("role") == "activity"]
    return any(isinstance(content, dict) and content.get("began") is True for content in held)


__all__ = ["is_start_save"]
