from __future__ import annotations

from typing import Any

import pytest
from django_spec_agents.persistence.types.run_end_reason import RunEndReason
from django_spec_agents.persistence.types.thread_run_state import ThreadRunState
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus

from django_ag_ui.persistence.ends_on_run import ends_on_run
from django_ag_ui.persistence.types.saved_run_mark import SavedRunMark

_MARK = SavedRunMark("r1", "m1")


def _state(status: Any = ThreadRunStatus.IDLE, **kwargs: Any) -> ThreadRunState:
    return ThreadRunState("t1", status, **{"last_run_id": "r1", **kwargs})


@pytest.mark.parametrize(
    ("mark", "state", "ends"),
    [
        (_MARK, None, True),
        (_MARK, _state(), True),
        (_MARK, _state(ThreadRunStatus.WAITING), True),
        (None, None, False),
        (SavedRunMark("r1", "m1", began=True), None, False),
        (SavedRunMark("r1", "m1", is_last=False), None, False),
        (_MARK, _state(last_run_id="r2"), False),
        (_MARK, _state(ThreadRunStatus.FAILED), False),
        (_MARK, _state(reason=RunEndReason.TIMED_OUT), False),
    ],
)
def test_a_thread_ends_on_the_run_that_left_it_as_it_is(mark: Any, state: Any, ends: bool) -> None:
    assert ends_on_run(mark, state) is ends
