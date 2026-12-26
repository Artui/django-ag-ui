from __future__ import annotations

from typing import Any

from ag_ui.core import ActivityMessage, Message, TextInputContent, UserMessage

from django_ag_ui.agent.address_digest import address_digest
from django_ag_ui.agent.file_digest import file_digest
from django_ag_ui.agent.types.said_prompt import SaidPrompt
from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE


def said_prompts(message: Message) -> list[SaidPrompt]:
    """What ``message`` says as the user: a prompt, or each one a tool enqueued."""
    if isinstance(message, UserMessage):
        content = message.content
        if isinstance(content, str):
            return [SaidPrompt(message.id, content, frozenset())]
        text = "".join(part.text for part in content if isinstance(part, TextInputContent))
        files = [_file(part) for part in content if not isinstance(part, TextInputContent)]
        return [SaidPrompt(message.id, text, frozenset(files))]
    if not isinstance(message, ActivityMessage):
        return []
    if message.activity_type != ENQUEUED_MESSAGES_ACTIVITY_TYPE:
        return []
    entries = [entry for entry in message.content.get("messages") or [] if isinstance(entry, dict)]
    said = [(e.get("id"), e.get("content")) for e in entries if e.get("role") == "user"]
    return [
        SaidPrompt(name, text, frozenset())
        for name, text in said
        if isinstance(name, str) and isinstance(text, str)
    ]


def _file(part: Any) -> str:
    """What names the file ``part`` shows: the digest of its bytes, or of its address."""
    return file_digest(part) or address_digest(str(part.source.value))


__all__ = ["said_prompts"]
