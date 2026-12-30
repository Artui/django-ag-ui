from __future__ import annotations

from typing import Any

import pytest
from ag_ui.core import ActivityMessage, AssistantMessage, Message, UserMessage

from django_ag_ui.constants import SAVED_RUN_ACTIVITY_TYPE
from django_ag_ui.persistence.split_saved_run import split_saved_run
from django_ag_ui.persistence.types.saved_run_mark import SavedRunMark
from django_ag_ui.persistence.utils import messages_from_jsonable, messages_to_jsonable
from django_ag_ui.persistence.with_saved_run import with_saved_run

_ROW: list[Message] = [
    UserMessage(id="u1", content="u1"),
    AssistantMessage(id="a1", content="a1"),
    UserMessage(id="u2", content="u2"),
    AssistantMessage(id="a2", content="a2"),
]


def _left(starts: tuple[str, ...], *names: str) -> tuple[str, ...]:
    """The starts a save of the whole row records, once a host left only ``names`` in it."""
    saved = with_saved_run(_ROW, SavedRunMark("r1", starts=starts))
    held = [m for m in saved if m.id in names or m.id.startswith("saved-run")]
    mark = split_saved_run(messages_from_jsonable(messages_to_jsonable(held)))[1]
    assert mark is not None
    return mark.starts


def test_the_record_holds_each_start_that_the_row_does_once() -> None:
    assert _left(("u2", "gone", "u2"), "u1", "a1", "u2", "a2") == ("u2",)


def test_what_follows_a_start_that_a_host_took_out_is_one_too() -> None:
    assert _left(("u2",), "u1", "a1", "a2") == ("u2", "a2")
    assert _left(("u1", "u2"), "a1", "u2", "a2") == ("u1", "u2", "a1")


def test_a_start_that_a_host_took_out_with_all_after_it_names_no_other() -> None:
    assert _left(("u2",), "u1", "a1") == ("u2",)


def test_a_start_that_the_record_does_not_list_as_stored_names_no_other() -> None:
    mark = {"run": "r1", "last": "a2", "said": [["u1", "p"]], "starts": ["x"]}
    record = ActivityMessage(id="s", activity_type=SAVED_RUN_ACTIVITY_TYPE, content=mark)
    read = split_saved_run([*_ROW, record])[1]

    assert read is not None
    assert read.starts == ("x",)


def test_a_record_without_starts_says_nothing_of_them() -> None:
    record = next(m for m in with_saved_run(_ROW, SavedRunMark("r1")) if m not in _ROW)

    assert "starts" not in messages_to_jsonable([record])[0]["content"]


@pytest.mark.parametrize("bad", [5, "u2", None])
def test_starts_that_are_no_list_are_read_as_none(bad: Any) -> None:
    assert SavedRunMark.of({"run": "r1", "last": "u1", "starts": bad}) == SavedRunMark("r1", "u1")


def test_a_start_that_is_no_name_is_left_out() -> None:
    mark = SavedRunMark.of({"run": "r1", "last": "u1", "starts": [5, "u1"]})

    assert mark == SavedRunMark("r1", "u1", starts=("u1",))
