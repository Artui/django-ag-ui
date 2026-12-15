from __future__ import annotations

from collections.abc import Sequence

from ag_ui.core import Message

from django_ag_ui.agent.is_sent_by_tool import is_sent_by_tool
from django_ag_ui.constants import SENT_BY_TOOL_FIELD


def lend_sent_by_tool(messages: Sequence[Message], stored: Sequence[Message]) -> list[Message]:
    """``messages``, each marked as a host tool's where ``stored`` marks its id and role so."""
    sent = {(message.id, message.role) for message in stored if is_sent_by_tool(message)}
    return [
        message.model_copy(
            update={"metadata": {**(message.metadata or {}), SENT_BY_TOOL_FIELD: True}}
        )
        if (message.id, message.role) in sent
        else message
        for message in messages
    ]


__all__ = ["lend_sent_by_tool"]
