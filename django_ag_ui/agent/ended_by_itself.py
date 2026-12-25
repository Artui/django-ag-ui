from __future__ import annotations

from typing import Any


async def ended_by_itself(steps: Any, run_id: str) -> bool:
    """Whether the run completed: one that failed can hold the mark of the run it resumed."""
    events = await steps.list_events(run_id=run_id)
    return any(event.kind == "run_completed" for event in events)


__all__ = ["ended_by_itself"]
