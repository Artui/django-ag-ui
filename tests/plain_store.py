from __future__ import annotations

from typing import Any

from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore


class PlainStore:
    """A conversation store written before ``save_existing``, noting what is asked of it."""

    def __init__(self) -> None:
        self._inner = DefaultConversationStore()
        self.calls: list[str] = []

    def __getattr__(self, name: str) -> Any:
        if name == "save_existing":
            raise AttributeError(name)
        if name in ("exists", "load", "save"):
            self.calls.append(name)
        return getattr(self._inner, name)


__all__ = ["PlainStore"]
