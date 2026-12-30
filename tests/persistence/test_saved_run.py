from __future__ import annotations

from typing import Any

import pytest
from ag_ui.core import ActivityMessage, Message, UserMessage

from django_ag_ui import GUIDES_OFFERED_EVENT_NAME
from django_ag_ui.constants import SAVED_RUN_ACTIVITY_TYPE
from django_ag_ui.persistence.message_digest import message_digest
from django_ag_ui.persistence.split_saved_run import split_saved_run
from django_ag_ui.persistence.types.host_change import HostChange
from django_ag_ui.persistence.types.saved_run_mark import SavedRunMark
from django_ag_ui.persistence.utils import messages_from_jsonable, messages_to_jsonable
from django_ag_ui.persistence.with_saved_run import with_saved_run


def _said(name: str) -> UserMessage:
    return UserMessage(id=name, role="user", content=f"says {name}")


def _record(content: dict[str, Any], name: str = "s") -> ActivityMessage:
    return ActivityMessage(
        id=name, role="activity", activity_type=SAVED_RUN_ACTIVITY_TYPE, content=content
    )


def _digest(message: Message) -> str:
    digest = message_digest(message)
    assert digest is not None
    return digest


def _added(message: Message) -> HostChange:
    return HostChange(message.id, (), _digest(message))


def _gone(message: Message, after: str | None = None) -> HostChange:
    return HostChange(message.id, (_digest(message),), None, after)


_ONE, _TWO, _THREE = _said("m1"), _said("m2"), _said("m3")
_SAID = [["m1", _digest(_ONE)], ["m2", _digest(_TWO)]]
_GUIDES = ActivityMessage(
    id="guides-offered-t1",
    role="activity",
    activity_type=GUIDES_OFFERED_EVENT_NAME,
    content={"names": ["tips"]},
)
_CHART = ActivityMessage(id="c1", role="activity", activity_type="chart", content={})


def test_the_record_is_stored_ahead_of_the_last_message_and_comes_back_apart() -> None:
    row = messages_to_jsonable(with_saved_run([_ONE, _TWO], SavedRunMark("r1")))

    assert row[1] == {
        "id": "saved-run-r1",
        "role": "activity",
        "activityType": "ag_ui.saved_run",
        "content": {"run": "r1", "last": "m2", "said": _SAID},
    }
    assert [message["id"] for message in row] == ["m1", "saved-run-r1", "m2"]
    mark = SavedRunMark("r1", "m2")
    assert split_saved_run(messages_from_jsonable(row)) == ([_ONE, _TWO], mark)


def test_the_record_of_a_runs_start_says_so_and_holds_what_was_asked() -> None:
    begun = SavedRunMark("r1", began=True, asked=("m2",))

    row = messages_to_jsonable(with_saved_run([_ONE, _TWO], begun))

    assert row[1]["content"] == {
        "run": "r1",
        "last": "m2",
        "said": _SAID,
        "began": True,
        "asked": ["m2"],
    }
    mark = SavedRunMark("r1", "m2", began=True, asked=("m2",))
    assert split_saved_run(messages_from_jsonable(row)) == ([_ONE, _TWO], mark)


def test_a_save_replaces_the_record_of_the_save_before() -> None:
    row = [*with_saved_run([_ONE], SavedRunMark("r1")), _TWO]

    left = SavedRunMark("r1", "m1", is_last=False, changed=(_added(_TWO),))
    assert split_saved_run(row) == ([_ONE, _TWO], left)
    again = with_saved_run(row, SavedRunMark("r2"))
    assert [message.id for message in again] == ["m1", "saved-run-r2", "m2"]


def test_the_guides_record_is_never_the_last_message() -> None:
    row = with_saved_run([_ONE, _GUIDES], SavedRunMark("r1"))

    assert split_saved_run(row) == ([_ONE, _GUIDES], SavedRunMark("r1", "m1"))
    # Its id is the same after each save, so it cannot tell that ``m2`` came.
    moved = SavedRunMark("r1", "m1", is_last=False, changed=(_added(_TWO),))
    assert split_saved_run([*row[:-1], _TWO, _GUIDES]) == ([_ONE, _TWO, _GUIDES], moved)


def test_the_last_message_may_be_an_activity() -> None:
    row = with_saved_run([_ONE, _CHART], SavedRunMark("r1"))

    assert split_saved_run(row) == ([_ONE, _CHART], SavedRunMark("r1", "c1"))


@pytest.mark.parametrize("messages", [[], [_GUIDES]], ids=["empty", "only-guides"])
def test_a_thread_that_says_nothing_gets_no_record(messages: list[Message]) -> None:
    assert with_saved_run(messages, SavedRunMark("r1")) == messages


def test_a_thread_with_no_record_names_no_run() -> None:
    assert split_saved_run([_ONE]) == ([_ONE], None)
    assert split_saved_run([_record({"run": "r1"})]) == ([], None)


@pytest.mark.parametrize(
    ("changed", "found"),
    [
        (lambda row: [*row, _THREE], [_added(_THREE)]),
        (lambda row: [*row, _CHART], []),
        (lambda row: row[:-1], [_gone(_TWO, "m1")]),
        (lambda row: [*row[:-1], _THREE], [_gone(_TWO, "m1"), _added(_THREE)]),
        (lambda row: [_THREE], [_gone(_ONE), _gone(_TWO, "m1"), _added(_THREE)]),
    ],
    ids=["added-to", "drawn-in", "cut", "last-replaced", "rewritten"],
)
def test_a_row_changed_after_the_save_no_longer_ends_where_its_run_left_it(
    changed: Any, found: list[HostChange]
) -> None:
    kept, _ = split_saved_run(row := with_saved_run([_ONE, _TWO], SavedRunMark("r1")))
    record = next(message for message in row if message not in kept)

    mark = SavedRunMark("r1", "m2", is_last=False, changed=tuple(found))
    assert split_saved_run([record, *changed(kept)]) == (changed(kept), mark)


@pytest.mark.parametrize(
    "content",
    [
        {},
        {"run": "r1"},
        {"last": "m1"},
        {"run": None, "last": "m1"},
        {"run": ["r1"], "last": "m1"},
    ],
)
def test_a_malformed_record_is_removed_and_names_no_run(content: dict[str, Any]) -> None:
    assert split_saved_run([_record(content), _ONE]) == ([_ONE], None)


@pytest.mark.parametrize("asked", [None, 5, "m1", [5, None]])
def test_a_malformed_list_of_what_was_asked_is_read_as_empty(asked: Any) -> None:
    record = _record({"run": "r1", "last": "m1", "began": True, "asked": asked})

    assert split_saved_run([record, _ONE]) == ([_ONE], SavedRunMark("r1", "m1", began=True))


def test_two_records_that_disagree_name_no_run() -> None:
    first, second = (_record({"run": run, "last": "m1"}, run) for run in ("r1", "r2"))

    assert split_saved_run([first, second, _ONE]) == ([_ONE], None)
    assert split_saved_run([first, first, _ONE]) == ([_ONE], SavedRunMark("r1", "m1"))
