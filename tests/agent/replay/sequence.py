from __future__ import annotations

from dataclasses import dataclass

from tests.agent.replay.host_change import HostChange
from tests.agent.replay.step import Step


@dataclass(frozen=True)
class Sequence:
    """The runs of one thread, fixed ahead of playing them so that every version gets the same."""

    name: str
    # How many messages the sliding window keeps, or ``None`` for no compaction.
    keep: int | None
    steps: list[Step | HostChange]
    # Whether the mount has a run store, which logs what each run streamed.
    logs: bool = True


__all__ = ["Sequence"]
