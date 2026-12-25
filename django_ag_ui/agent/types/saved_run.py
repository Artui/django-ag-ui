from __future__ import annotations

from dataclasses import dataclass

from django_ag_ui.agent.types.unsaved_run import UnsavedRun


@dataclass(frozen=True)
class SavedRun(UnsavedRun):
    """The resumed run where its log shows that the thread's row holds the prompts posted to it."""


__all__ = ["SavedRun"]
