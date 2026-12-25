from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from ag_ui.core import RunAgentInput


def logged_start(events: Iterable[dict[str, Any]]) -> RunAgentInput | None:
    """The input the run logged at its start, which leaves out the fields that were empty."""
    kept = (e["input"] for e in events if e["type"] == "RUN_STARTED" and "input" in e)
    start = next(kept, None)
    if start is None:
        return None
    return RunAgentInput.model_validate({"state": None, "forwardedProps": None, **start})


__all__ = ["logged_start"]
