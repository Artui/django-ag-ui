from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Delivery:
    """The ``enqueue`` call a dumped message came from: a type no posted metadata can hold."""

    KEY = "django_ag_ui_enqueued"

    enqueue_id: str

    @staticmethod
    def told(part: Any) -> str | None:
        """What the mark knows ``part`` by: the call it answers, else when it was made."""
        if call_id := getattr(part, "tool_call_id", None):
            return call_id
        made = getattr(part, "timestamp", None)
        return None if made is None else made.isoformat()


__all__ = ["Delivery"]
