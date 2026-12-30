from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ag_ui.core import Message

from django_ag_ui.agent.run_transcript import RunTranscript
from django_ag_ui.persistence.types.host_change import HostChange


@dataclass(frozen=True)
class RunThread:
    """The stored thread a run left, or began on where ``began``; then its steps follow."""

    run_id: str
    messages: tuple[Message, ...] | None
    """``None`` where nothing stored says it: the model's history is then the thread."""
    began: bool = False
    transcript: RunTranscript | None = None
    copy: dict[str, Any] | None = None
    """The log's copy of the thread it began on, where another branch has the row."""
    asked: tuple[str, ...] = ()
    """The prompts of runs that never ended."""
    sent: tuple[Message, ...] = ()
    """What its log says it was sent."""
    before: RunThread | None = None
    """What the run it resumed left, where nothing stored says the thread it began on."""
    saved: bool = False
    """Whether the row is what the run stored as it ended, so that nothing is added to it."""
    changed: tuple[HostChange, ...] = ()
    """What a host changed in the stored thread, on the run that is resumed."""


__all__ = ["RunThread"]
