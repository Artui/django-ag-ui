from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ag_ui.core import Message
from pydantic_ai.messages import ModelMessage

from django_ag_ui.agent.run_transcript import RunTranscript
from django_ag_ui.persistence.types.host_change import HostChange
from django_ag_ui.persistence.types.saved_run_mark import SavedRunMark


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
    starts: tuple[str, ...] = ()
    """Where posts were added to turns that they did not show, on the run that is resumed."""
    history: tuple[ModelMessage, ...] = ()
    """What the model of a killed run had read, on the last run of a thread that a prompt joins."""

    @classmethod
    def recorded(cls, mark: SavedRunMark | None) -> RunThread | None:
        """What ``mark`` says of the run that stored a thread."""
        if mark is None:
            return None
        return cls(mark.run_id, None, mark.began, changed=mark.changed, starts=mark.starts)


__all__ = ["RunThread"]
