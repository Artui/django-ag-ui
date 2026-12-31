from __future__ import annotations

from hashlib import sha256
from typing import Any

from ag_ui.core import AssistantMessage, Message, UserMessage

_LENGTH = 12
_INLINE_SOURCE = "data"


def message_digest(message: Message) -> str | None:
    """The text alone, as a store may take the bytes off a row and a dump may break a line."""
    if isinstance(message, UserMessage):
        content = message.content
        said = [content] if isinstance(content, str) else [_said(part) for part in content]
        return "p" + _digest("".join(said))
    if isinstance(message, AssistantMessage) and message.content:
        return "a" + _digest(message.content.replace("\n", ""))
    return None


def _said(part: Any) -> str:
    source = getattr(part, "source", None)
    if source is None:
        return getattr(part, "text", "")
    return "" if source.type == _INLINE_SOURCE else str(source.value)


def _digest(text: str) -> str:
    return sha256(text.encode()).hexdigest()[:_LENGTH]


__all__ = ["message_digest"]
