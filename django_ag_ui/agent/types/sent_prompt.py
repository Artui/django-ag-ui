from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from django_ag_ui.agent.types.client_prompt import ClientPrompt


@dataclass(frozen=True)
class SentPrompt:
    """What a dumped prompt was posted as: a type no posted metadata can hold."""

    KEY = "django_ag_ui_sent_prompt"

    # ``None`` where the server added the prompt beside one that the client posted.
    prompt: ClientPrompt | None

    @classmethod
    def of(cls, message: Any) -> SentPrompt | None:
        mark = (message.metadata or {}).get(cls.KEY)
        return mark if isinstance(mark, cls) else None


__all__ = ["SentPrompt"]
