from __future__ import annotations

from dataclasses import dataclass

from ag_ui.core import ToolMessage

from django_ag_ui.persistence.types.run_stop import RunStop


@dataclass(frozen=True)
class StopPost:
    """What a page tells of a run it does not follow with another, and its tools' results."""

    run_id: str
    stop: RunStop
    results: tuple[ToolMessage, ...]


__all__ = ["StopPost"]
