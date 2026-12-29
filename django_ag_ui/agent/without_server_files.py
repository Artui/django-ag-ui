from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from typing import Any

from ag_ui.core import Message
from pydantic_ai.messages import ModelMessage
from pydantic_ai.ui._utils import get_ui_message_id

from django_ag_ui.agent.file_digest import file_digest
from django_ag_ui.agent.strip_binary_content import strip_binary_content
from django_ag_ui.agent.types.sent_prompt import SentPrompt
from django_ag_ui.constants import CLIENT_FILES_KEY, CLIENT_METADATA_KEY


def without_server_files(
    history: Sequence[ModelMessage], dumped: Sequence[Message]
) -> list[Message]:
    """``history`` as ``dumped``, its prompts keeping only the inline files the client sent."""
    marks: dict[str | None, dict[str, Any]] = {}
    for message in history:
        held = {key: value for key, value in (message.metadata or {}).items() if value}
        marks.setdefault(get_ui_message_id(message), {}).update(held)
    kept: list[Message] = []
    for message in dumped:
        held = marks.get(message.id, {})
        files, metadata = held.get(CLIENT_FILES_KEY), held.get(CLIENT_METADATA_KEY)
        if mark := SentPrompt.of(message):
            files = mark.prompt.files if mark.prompt else None
            metadata = mark.prompt.metadata if mark.prompt else None
        if files and isinstance(message.content, list):
            left: Counter[str | None] = Counter(files)
            parts = []
            for part in message.content:
                digest = file_digest(part)
                if digest is None or left[digest]:
                    left[digest] -= 1
                    parts.append(part)
            shown = [message.model_copy(update={"content": parts})] if parts else []
        else:
            shown = strip_binary_content([message])
        if metadata:
            shown = [
                one.model_copy(update={"metadata": {**metadata, **(one.metadata or {})}})
                for one in shown
            ]
        kept += shown
    return kept


__all__ = ["without_server_files"]
