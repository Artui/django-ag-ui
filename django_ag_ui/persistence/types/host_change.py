from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class HostChange:
    """A prompt or an answer that a host added to a stored thread, reworded or took out."""

    KEY = "django_ag_ui_host_changes"

    id: str
    was: tuple[str, ...]
    """The digest of each text a run stored it with: none where the host added it."""
    now: str | None
    """The digest of what the row holds, or ``None`` where it holds no text of it."""
    after: str | None = None
    """The prompt whose turn it was in."""

    @classmethod
    def of(cls, content: Any) -> HostChange | None:
        """The change ``content`` records, or ``None`` where it is not one a run writes."""
        if not isinstance(content, Mapping):
            return None
        name, was, now = content.get("id"), content.get("was"), content.get("now")
        after = content.get("after")
        if not isinstance(name, str) or not isinstance(was, list):
            return None
        texts = tuple(one for one in was if isinstance(one, str))
        now, after = (one if isinstance(one, str) else None for one in (now, after))
        return cls(name, texts, now, after)

    def content(self) -> dict[str, Any]:
        whole = {"id": self.id, "was": [*self.was], "now": self.now, "after": self.after}
        return {key: value for key, value in whole.items() if value is not None}


__all__ = ["HostChange"]
