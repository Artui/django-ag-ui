from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from ag_ui.core import ActivitySnapshotEvent
from pydantic import ValidationError
from pydantic_ai.messages import ToolReturnPart

from django_ag_ui.constants import A2UI_ACTIVITY_TYPE, A2UI_SURFACE_ID_PREFIX
from django_ag_ui.widgets.types.drawn_surface import DrawnSurface


async def find_drawn_surfaces(
    store: Any, thread_id: str, call_ids: Iterable[str]
) -> dict[str, DrawnSurface]:
    """Each call's surface, from the newest run that made the call, whose times are true."""
    found: dict[str, DrawnSurface] = {}
    wanted = set(call_ids)
    runs = await store.list_runs(conversation_id=thread_id) if wanted else []
    for run in reversed(runs):
        made = wanted & {event.tool_call_id for event in await store.list_events(run_id=run.run_id)}
        if not made:
            continue
        snapshot = await store.latest_snapshot(run_id=run.run_id, include_interrupted=True)
        messages = [] if snapshot is None else snapshot.messages
        for part in (part for message in messages for part in message.parts):
            if isinstance(part, ToolReturnPart) and part.tool_call_id in made:
                operations = _painted(part.metadata, part.tool_call_id)
                if operations is not None:
                    found[part.tool_call_id] = DrawnSurface(operations, part.tool_call_id, messages)
        wanted -= found.keys()
        if not wanted:
            break
    return found


def _painted(metadata: Any, call_id: str) -> list[dict[str, Any]] | None:
    """The operations of the activity a return carries: an event, or its stored fields."""
    message_id = f"{A2UI_SURFACE_ID_PREFIX}{call_id}"
    for entry in metadata if isinstance(metadata, list) else [metadata]:
        try:
            event = ActivitySnapshotEvent.model_validate(entry)
        except ValidationError:
            continue
        if event.activity_type == A2UI_ACTIVITY_TYPE and event.message_id == message_id:
            return event.content["a2ui_operations"]
    return None


__all__ = ["find_drawn_surfaces"]
