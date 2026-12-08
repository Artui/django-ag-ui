from __future__ import annotations

import json
from typing import Any

from django_ag_ui.constants import PLACE_CONTEXT


def place_route_id(run_input: Any) -> str | None:
    """The ``route_id`` the run's place entry claims, or ``None`` when absent or unreadable."""
    for entry in run_input.context:
        if entry.description != PLACE_CONTEXT:
            continue
        try:
            place = json.loads(entry.value)
        except ValueError:
            return None
        route = place.get("route_id") if isinstance(place, dict) else None
        return route if isinstance(route, str) and route else None
    return None
