from __future__ import annotations

from typing import Any

from django_ag_ui.constants import SENT_BY_TOOL_FIELD

_PAIRED_ROLES = frozenset({"tool", "activity"})


def is_sent_by_tool(item: Any) -> bool:
    """Whether a message or event is marked as a host tool's; a call or its result never is."""
    if getattr(item, "role", None) in _PAIRED_ROLES or getattr(item, "tool_calls", None):
        return False
    return (item.metadata or {}).get(SENT_BY_TOOL_FIELD) is True


__all__ = ["is_sent_by_tool"]
