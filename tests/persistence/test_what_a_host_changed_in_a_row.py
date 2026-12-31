from __future__ import annotations

from typing import Any

import pytest
from ag_ui.core import AssistantMessage, Message, ToolMessage, UserMessage

from django_ag_ui.persistence.host_changes import host_changes
from django_ag_ui.persistence.message_digest import message_digest
from django_ag_ui.persistence.split_saved_run import split_saved_run
from django_ag_ui.persistence.types.host_change import HostChange
from django_ag_ui.persistence.types.saved_run_mark import SavedRunMark
from django_ag_ui.persistence.utils import messages_from_jsonable, messages_to_jsonable
from django_ag_ui.persistence.with_host_texts import with_host_texts
from django_ag_ui.persistence.with_saved_run import with_saved_run


def _asked(name: str, text: Any = None) -> UserMessage:
    return UserMessage(id=name, content=text or f"says {name}")


def _told(name: str, text: str | None = None) -> AssistantMessage:
    return AssistantMessage(id=name, content=f"says {name}" if text is None else text)


def _digest(message: Message) -> str:
    digest = message_digest(message)
    assert digest is not None
    return digest


def _part(kind: str, value: str) -> dict[str, Any]:
    return {"type": "image", "source": {"type": kind, "value": value, "mimeType": "image/png"}}


_TEXT = {"type": "text", "text": "look"}
_U1, _A1, _U2, _A2 = _asked("u1"), _told("a1"), _asked("u2"), _told("a2")
_ROW: list[Message] = [_U1, _A1, _U2, _A2]


def _after(*rows: list[Message]) -> tuple[HostChange, ...]:
    """What is found once a host left each of ``rows``, and a run saved it as it was."""
    saved = with_saved_run(_ROW, SavedRunMark("r1"))
    mark = None
    for row in rows:
        record = next(m for m in saved if m not in _ROW and m.id.startswith("saved-run"))
        held = messages_from_jsonable(messages_to_jsonable([record, *row]))
        kept, mark = split_saved_run(held)
        assert mark is not None
        saved = with_saved_run(kept, mark)
    assert mark is not None
    return mark.changed


@pytest.mark.parametrize(
    ("one", "other", "same"),
    [
        (_asked("a", "x"), _asked("b", "x"), True),
        (_asked("a", "x"), _asked("a", "y"), False),
        (_asked("a", "x"), _told("a", "x"), False),
        (_told("a", "x\ny"), _told("a", "xy"), True),
        (_asked("a", [_TEXT]), _asked("a", [_TEXT, _part("data", "aGk=")]), True),
        (_asked("a", [_TEXT]), _asked("a", [_TEXT, _part("url", "https://x.test/1")]), False),
    ],
    ids=["id", "text", "role", "line-break", "inline-file", "linked-file"],
)
def test_a_digest_tells_what_a_host_can_change(one: Message, other: Message, same: bool) -> None:
    assert (_digest(one) == _digest(other)) is same


@pytest.mark.parametrize(
    "message", [_told("a", ""), ToolMessage(id="t", content="x", tool_call_id="c")]
)
def test_what_says_nothing_of_its_own_has_no_digest(message: Message) -> None:
    assert message_digest(message) is None


@pytest.mark.parametrize(
    ("row", "found"),
    [
        (_ROW, []),
        ([_A1, _U2, _A2], [HostChange("u1", (_digest(_U1),), None)]),
        ([_U1, _U2, _A2], [HostChange("a1", (_digest(_A1),), None, "u1")]),
        ([_U1, _told("a1", ""), _U2, _A2], [HostChange("a1", (_digest(_A1),), None, "u1")]),
        (
            [_U1, _A1, _asked("u2", "new"), _A2],
            [HostChange("u2", (_digest(_U2),), _digest(_asked("u2", "new")), "u1")],
        ),
        ([*_ROW, _asked("u9")], [HostChange("u9", (), _digest(_asked("u9")))]),
    ],
    ids=["nothing", "prompt-out", "answer-out", "emptied", "reworded", "added"],
)
def test_what_a_host_did_to_a_row_is_found(row: list[Message], found: list[HostChange]) -> None:
    assert _after(row) == tuple(found)


def test_a_change_is_kept_by_later_saves_with_every_text_it_replaced() -> None:
    first, second = _asked("u1", "one"), _asked("u1", "two")
    was = (_digest(_U1), _digest(first))

    assert _after([first, _A1], [second, _A1])[0] == HostChange("u1", was, _digest(second))
    assert _after([_A1], [_A1], [_A1])[0] == HostChange("u1", (_digest(_U1),), None)


def test_what_a_host_added_is_never_told_as_reworded_and_goes_with_it() -> None:
    added, again = _asked("u9"), _asked("u9", "again")

    assert _after([*_ROW, added], [*_ROW, again]) == (HostChange("u9", (), _digest(again)),)
    assert _after([*_ROW, added], _ROW) == ()


def test_a_change_that_the_thread_no_longer_shows_is_dropped() -> None:
    gone = HostChange("u1", (_digest(_U1),), None)
    reworded = HostChange("u2", (_digest(_U2),), _digest(_asked("u2", "new")))
    mark = SavedRunMark("r2", changed=(gone, reworded))

    assert split_saved_run(with_saved_run(_ROW, mark))[1] == SavedRunMark("r2", "a2")


def test_a_row_with_no_digests_tells_of_no_change() -> None:
    assert host_changes((), [HostChange("u1", ("p1",), None)], _ROW) == []


@pytest.mark.parametrize(
    "bad",
    [
        {"said": 5, "changed": 5},
        {"said": [5, ["u1"], ["u1", 5], ["u1", "p", "x"], "ab"], "changed": [5, {"id": "u1"}]},
        {"changed": [{"id": 5, "was": []}, {"id": "u1", "was": "p"}]},
    ],
)
def test_a_malformed_list_in_the_record_is_read_as_empty(bad: dict[str, Any]) -> None:
    assert SavedRunMark.of({"run": "r1", "last": "u1", **bad}) == SavedRunMark("r1", "u1")


def test_a_malformed_text_of_a_change_is_left_out() -> None:
    held = {"id": "u1", "was": ["p1", 5], "now": 5, "after": 5}

    assert HostChange.of(held) == HostChange("u1", ("p1",), None)


@pytest.mark.parametrize(
    ("thread", "left"),
    [
        ([_U1, _A1], ["says u1", "new"]),
        ([_U1, _told("x", "says a1"), _told("y", "says a1")], ["says u1", "new", "says a1"]),
        ([_U2, _told("x", "says a1")], ["says u2", "says a1"]),
        ([_U1, _told("a1", "other")], ["says u1", "other"]),
        ([_U1, _told("a1", "other"), _told("x", "says a1")], ["says u1", "other", "says a1"]),
    ],
    ids=["by-id", "by-text-once", "in-another-turn", "another-text", "its-id-is-there"],
)
def test_an_answer_of_an_earlier_run_is_changed_only_where_it_is_the_one(
    thread: list[Message], left: list[str]
) -> None:
    now = _told("a1", "new")
    change = HostChange("a1", (_digest(_A1),), _digest(now), "u1")

    assert [m.content for m in with_host_texts(thread, [change], [_U1, now])] == left


def test_what_a_host_took_out_of_the_row_goes_from_the_thread_of_an_earlier_run() -> None:
    gone = [HostChange("u1", (_digest(_U1),), None), HostChange("a1", (_digest(_A1),), None, "u1")]

    assert with_host_texts(_ROW, gone, [_U2, _A2]) == [_U2, _A2]


def test_an_answer_the_row_still_holds_is_not_taken_for_one_that_said_the_same() -> None:
    gone = HostChange("a1", (_digest(_told("a1", "Done")),), None, "u1")
    row = [_U1, _told("a2", "Done")]

    assert with_host_texts(row, [gone], row) == row


def test_a_message_the_host_puts_back_is_a_change_and_not_an_added_one() -> None:
    [change] = _after([_U1, _A1, _A2], [_U1, _A1, _U2, _A2])

    assert (change.id, change.was, change.now) == ("u2", (_digest(_U2),), _digest(_U2))


def test_an_answer_changed_twice_stays_one_of_its_turn_when_its_prompt_is_gone() -> None:
    changes = _after([_told("a1", "one"), _U2, _A2], [_told("a1", "two"), _U2, _A2])

    assert {change.id: change.after for change in changes} == {"u1": None, "a1": "u1"}
