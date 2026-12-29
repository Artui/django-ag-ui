from __future__ import annotations

from dataclasses import dataclass, field

from django_ag_ui.agent.types.logged_thread import LoggedThread
from django_ag_ui.agent.types.saved_run import SavedRun


@dataclass(frozen=True)
class SettledRun(SavedRun):
    """The resumed run where what the thread held at its end is known, so nothing is inferred."""

    logged: LoggedThread | None = field(default=None, kw_only=True)
    """What its log holds, or ``None`` where the run was the last to save the thread's row."""


__all__ = ["SettledRun"]
