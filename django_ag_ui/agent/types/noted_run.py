from __future__ import annotations

from dataclasses import dataclass

from ag_ui.core import ActivityMessage, Message

from django_ag_ui.agent.types.unsaved_run import UnsavedRun


@dataclass(frozen=True)
class NotedRun(UnsavedRun):
    """An unsaved run whose tools enqueued messages, with all it streamed in order."""

    steps: tuple[Message, ...]

    @property
    def notes(self) -> list[ActivityMessage]:
        return [step for step in self.steps if isinstance(step, ActivityMessage)]


__all__ = ["NotedRun"]
