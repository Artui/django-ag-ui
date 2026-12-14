from __future__ import annotations

from typing import Any

from ag_ui.core import ActivitySnapshotEvent
from pydantic import ValidationError
from pydantic_ai.messages import ToolReturnPart

from django_ag_ui.constants import A2UI_ACTIVITY_TYPE, A2UI_SURFACE_ID_PREFIX
from django_ag_ui.widgets.types.drawn_surface import DrawnSurface


async def find_drawn_surface(store: Any, thread_id: str, message_id: str) -> DrawnSurface | None:
    """The surface ``message_id`` names, from the run that painted it, whose times are true."""
    call_id = message_id.removeprefix(A2UI_SURFACE_ID_PREFIX)
    if not call_id or call_id == message_id:
        return None
    for run in reversed(await store.list_runs(conversation_id=thread_id)):
        if await store.get_tool_effect(run_id=run.run_id, tool_call_id=call_id) is None:
            continue
        snapshot = await store.latest_snapshot(run_id=run.run_id, include_interrupted=True)
        messages = [] if snapshot is None else snapshot.messages
        for part in (part for message in messages for part in message.parts):
            if isinstance(part, ToolReturnPart) and part.tool_call_id == call_id:
                operations = _painted(part.metadata, message_id)
                if operations is not None:
                    return DrawnSurface(operations, call_id, messages)
    return None


def _painted(metadata: Any, message_id: str) -> list[dict[str, Any]] | None:
    """The operations of the activity a return carries: an event, or its stored fields."""
    for entry in metadata if isinstance(metadata, list) else [metadata]:
        try:
            event = ActivitySnapshotEvent.model_validate(entry)
        except ValidationError:
            continue
        if event.activity_type == A2UI_ACTIVITY_TYPE and event.message_id == message_id:
            return event.content["a2ui_operations"]
    return None


__all__ = ["find_drawn_surface"]
