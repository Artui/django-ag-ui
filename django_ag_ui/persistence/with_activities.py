from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ag_ui.core import ActivityMessage, ActivitySnapshotEvent

from django_ag_ui.persistence.types.thread_activity import ThreadActivity
from django_ag_ui.persistence.utils import messages_to_jsonable


def with_activities(
    messages: Sequence[dict[str, Any]], activities: Sequence[ThreadActivity]
) -> list[dict[str, Any]]:
    """``messages`` with each activity at its anchor, or in place of the copy they hold."""
    anchors: dict[str, str | None] = {}
    drawings: dict[str, dict[str, Any]] = {}
    known = {message.get("id") for message in messages}
    kept = {message.get("id") for message in messages if message["role"] == "activity"}
    for activity in activities:
        message_id, anchor = activity.event.message_id, activity.after_message_id
        anchors.setdefault(message_id, anchor if anchor in known else None)
        drawings[message_id] = _as_message(activity.event)
    following: dict[str | None, list[dict[str, Any]]] = {}
    for message_id, anchor in anchors.items():
        if message_id not in kept:
            following.setdefault(anchor, []).append(drawings[message_id])
    trailing = following.pop(None, [])
    merged: list[dict[str, Any]] = []
    for message in messages:
        message_id = message.get("id")
        merged.append(drawings.get(message_id, message) if message_id in kept else message)
        merged.extend(following.get(message_id, ()))
    return [*merged, *trailing]


def _as_message(event: ActivitySnapshotEvent) -> dict[str, Any]:
    """The transcript message a live ``ACTIVITY_SNAPSHOT`` becomes in the client."""
    message = ActivityMessage(
        id=event.message_id, activity_type=event.activity_type, content=event.content
    )
    return messages_to_jsonable([message])[0]


__all__ = ["with_activities"]
