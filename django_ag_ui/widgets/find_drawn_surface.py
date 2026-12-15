from __future__ import annotations

from typing import Any

from django_ag_ui.constants import A2UI_SURFACE_ID_PREFIX
from django_ag_ui.widgets.find_drawn_surfaces import find_drawn_surfaces
from django_ag_ui.widgets.types.drawn_surface import DrawnSurface


async def find_drawn_surface(store: Any, thread_id: str, message_id: str) -> DrawnSurface | None:
    """The surface ``message_id`` names, as ``find_drawn_surfaces`` finds it."""
    call_id = message_id.removeprefix(A2UI_SURFACE_ID_PREFIX)
    if not call_id or call_id == message_id:
        return None
    return (await find_drawn_surfaces(store, thread_id, [call_id])).get(call_id)


__all__ = ["find_drawn_surface"]
