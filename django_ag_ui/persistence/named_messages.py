from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from django_ag_ui.agent.guides_offered import GUIDES_OFFERED_EVENT_NAME
from django_ag_ui.constants import SAVED_RUN_ACTIVITY_TYPE

_RECORDS = (GUIDES_OFFERED_EVENT_NAME, SAVED_RUN_ACTIVITY_TYPE)


def named_messages(messages: Sequence[Any], thread_id: str) -> list[Any]:
    """Stored ``messages``, one with no id given its place's, not counting the server's records."""
    held = {message.get("id") for message in messages if isinstance(message, dict)}
    named: list[Any] = []
    at = 0
    for message in messages:
        if not isinstance(message, dict) or message.get("activityType") in _RECORDS:
            named.append(message)
            continue
        if message.get("id") is None:
            made = f"{thread_id}-{at}"
            while made in held:
                made += "-"
            message = {**message, "id": made}
        named.append(message)
        at += 1
    return named


__all__ = ["named_messages"]
