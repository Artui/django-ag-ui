from __future__ import annotations

from dataclasses import dataclass, replace
from hashlib import sha256
from typing import ClassVar

from ag_ui.core import TextInputContent, UserMessage


@dataclass(frozen=True)
class ThreadPrompt:
    """One prompt of a thread, as each step snapshot lists them in order."""

    KEY: ClassVar[str] = "django_ag_ui_thread_prompts"

    id: str
    # Digests: the snapshot holds what the prompt says once already.
    text: str
    files: list[str]
    # Prompts sent together share a number, and one answer.
    turn: int = 0

    @classmethod
    def of(cls, message: UserMessage, turn: int = 0) -> ThreadPrompt:
        content = message.content
        parts = [TextInputContent(text=content)] if isinstance(content, str) else content
        text = "".join(part.text for part in parts if isinstance(part, TextInputContent))
        files = [_file(part) for part in parts if not isinstance(part, TextInputContent)]
        return cls(message.id, _digest(text), [_digest(file) for file in files], turn)

    def likeness(self, message: UserMessage) -> tuple[bool, bool]:
        """Whether ``message`` says the same, then whether it holds the same files."""
        other = ThreadPrompt.of(message)
        return self.text == other.text, self.files == other.files

    def in_turn(self, turn: int) -> ThreadPrompt:
        return replace(self, turn=turn)


def _file(part: object) -> str:
    held = getattr(part, "source", part)
    return str(getattr(held, "value", None) or getattr(held, "data", None) or held)


def _digest(text: str) -> str:
    return sha256(text.encode()).hexdigest()


__all__ = ["ThreadPrompt"]
