from __future__ import annotations

from typing import Any

from ag_ui.core import TextInputContent, UserMessage

from django_ag_ui.agent.address_digest import address_digest
from django_ag_ui.agent.file_digest import file_digest
from django_ag_ui.agent.types.said_prompt import SaidPrompt


def said_prompt_of(message: UserMessage) -> SaidPrompt:
    """What ``message`` says: its text, and what names each of its files."""
    content = message.content
    if isinstance(content, str):
        return SaidPrompt(message.id, content, frozenset())
    text = "".join(part.text for part in content if isinstance(part, TextInputContent))
    files = [_file(part) for part in content if not isinstance(part, TextInputContent)]
    return SaidPrompt(message.id, text, frozenset(files))


def _file(part: Any) -> str:
    """What names the file ``part`` shows: the digest of its bytes, or of its address."""
    return file_digest(part) or address_digest(str(part.source.value))


__all__ = ["said_prompt_of"]
