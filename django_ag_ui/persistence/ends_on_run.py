from __future__ import annotations

from django_spec_agents.persistence.types.thread_run_state import ThreadRunState
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus

from django_ag_ui.persistence.types.saved_run_mark import SavedRunMark


def ends_on_run(mark: SavedRunMark | None, state: ThreadRunState | None) -> bool:
    """Whether the thread is as the run of ``mark`` left it: ended by itself, and none since."""
    if mark is None or mark.began or not mark.is_last:
        return False
    if state is None:
        return True
    failed = state.status is ThreadRunStatus.FAILED or state.reason is not None
    return state.last_run_id == mark.run_id and not failed


__all__ = ["ends_on_run"]
