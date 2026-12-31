from __future__ import annotations

from typing import Any

import pytest
from ag_ui.core import AssistantMessage, ToolMessage, UserMessage
from django_spec_agents.persistence.types.conversation import Conversation

from django_ag_ui.persistence.stopped_results import stopped_results
from django_ag_ui.persistence.types.run_stop import RunStop
from django_ag_ui.persistence.types.saved_run_mark import SavedRunMark
from django_ag_ui.persistence.utils import messages_to_jsonable
from django_ag_ui.persistence.with_saved_run import with_saved_run

_TOLD = ToolMessage(id="m3", role="tool", tool_call_id="c1", content="blue")
_ROW = [
    UserMessage(id="m1", role="user", content="pick"),
    AssistantMessage(id="m2", role="assistant", content="picking"),
    _TOLD,
]
_STOP = SavedRunMark("r1", stopped=RunStop("round-limit", 10))


def _stored(mark: SavedRunMark, *more: Any) -> Conversation:
    return Conversation("t1", [*messages_to_jsonable(with_saved_run(_ROW, mark)), *more])


def test_a_thread_ends_on_the_results_its_stop_came_with() -> None:
    assert stopped_results(_stored(_STOP), "r1") == [_TOLD]


@pytest.mark.parametrize(
    "stored",
    [
        None,
        Conversation("t1", messages_to_jsonable(_ROW)),
        _stored(SavedRunMark("r1")),
        _stored(SavedRunMark("r2", stopped=RunStop("round-limit"))),
        _stored(_STOP, {"id": "m4", "role": "user", "content": "from the host"}),
        _stored(_STOP, {"id": "m4", "role": "tool", "toolCallId": "c1", "content": "red"}),
        _stored(_STOP, {"id": "m4", "role": "nobody"}),
        _stored(_STOP, "not a message"),
    ],
    ids=[
        "none",
        "no-record",
        "no-stop",
        "another-run",
        "prompted",
        "added-to",
        "unreadable",
        "no-dict",
    ],
)
def test_any_other_thread_has_none(stored: Conversation | None) -> None:
    assert stopped_results(stored, "r1") == []


def test_the_record_keeps_only_a_stop_and_calls_it_can_read() -> None:
    content = {
        "run": "r1",
        "last": "m1",
        "waits": ["c1", 5],
        "left": ["c2", 5],
        "stopped": {"reason": "bored"},
    }

    assert SavedRunMark.of(content) == SavedRunMark("r1", "m1", waits=("c1",), left=("c2",))
    assert SavedRunMark.of({**content, "waits": "c1", "left": "c2"}) == SavedRunMark("r1", "m1")
