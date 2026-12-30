from __future__ import annotations

from dataclasses import dataclass

from tests.agent.replay.host_change import HostChange
from tests.agent.replay.step import Step


@dataclass(frozen=True)
class Sequence:
    """The runs of one thread, fixed ahead of playing them so that every version gets the same."""

    name: str
    # The messages a sliding window keeps, or no window.
    keep: int | None
    steps: list[Step | HostChange]
    logs: bool = True
    # How many of the first steps ran on the release before a run's start was saved and marked.
    older: int = 0


__all__ = ["Sequence"]
