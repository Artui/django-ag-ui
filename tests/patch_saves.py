from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore


def patch_saves(
    monkeypatch: pytest.MonkeyPatch, saves: Callable[..., Any], store: Any = None
) -> None:
    """Call ``saves(save, conversation, request=...)`` for each save of ``store``, or a new one."""
    for name in ("save", "save_existing" if store else "_save_existing_offered"):
        real = getattr(store or DefaultConversationStore, name)

        async def on_store(conversation: Any, *, _real: Any = real, **options: Any) -> Any:
            return await saves(_real, conversation, **options)

        async def on_class(
            self: Any, conversation: Any, *, _real: Any = real, **options: Any
        ) -> Any:
            return await saves(partial(_real, self), conversation, **options)

        target, patched = (store, on_store) if store else (DefaultConversationStore, on_class)
        monkeypatch.setattr(target, name, patched)


__all__ = ["patch_saves"]
