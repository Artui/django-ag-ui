from __future__ import annotations

from typing import Any

import pytest
from ag_ui.core import Message
from pydantic import TypeAdapter

from django_ag_ui.agent.thread_before_run import ThreadBeforeRun
from tests.agent.test_a_run_logs_the_thread_it_began_on import (
    _CHART,
    _EARLIER,
    _NEW,
    _SEE,
    _image,
)
from tests.agent.test_replay_head import _answer, _asking, _call, _draw, _run, _said, _text, _user

_THOUGHT = {"id": "g0", "role": "reasoning", "content": "a passing thought"}
_LATER = [
    {"id": "u8", "role": "user", "content": "and then"},
    {"id": "g8", "role": "reasoning", "content": "a second thought"},
    {"id": "a8", "role": "assistant", "content": "this"},
]
_HELPED = {"id": "s0", "role": "assistant", "content": "helped", "subagentRunId": "s"}


def _left(
    thread: list[dict[str, Any]], row: list[dict[str, Any]], *events: dict[str, Any], **run: Any
) -> list[dict[str, Any]] | None:
    """What an ended run that began on ``thread`` opens with, its row now ``row``."""
    kept = {"messages": thread, "cut": {}}
    log = _run(
        {"type": "CUSTOM", "name": "ag_ui.thread_before_run", "value": kept},
        *events,
        **run,
    )
    return ThreadBeforeRun.read(log, row, ended=True)


def test_what_a_row_never_held_stays_beside_the_turns_it_kept() -> None:
    thread = [_EARLIER[0], _THOUGHT, _EARLIER[1], _HELPED, _CHART, *_LATER]

    assert _left(thread, [*_EARLIER, _LATER[0], _LATER[2]]) == thread


def test_a_thought_a_drawing_and_a_subagents_words_go_with_the_turn_a_row_dropped() -> None:
    thread = [_EARLIER[0], _THOUGHT, _EARLIER[1], _HELPED, _CHART, *_LATER]

    assert _left(thread, [_LATER[0], _LATER[2]]) == _LATER


def test_a_thought_goes_with_the_answer_it_led_to_and_not_with_the_one_before() -> None:
    thread = [_EARLIER[0], _THOUGHT, _EARLIER[1], *_LATER]

    assert _left(thread, [_EARLIER[0], _LATER[0], _LATER[2]]) == [_EARLIER[0], *_LATER]
    assert _left(thread, [*_EARLIER, _LATER[0]]) == [
        _EARLIER[0],
        _THOUGHT,
        _EARLIER[1],
        _LATER[0],
    ]


def test_a_thought_or_a_drawing_a_row_holds_stays_whatever_went_beside_it() -> None:
    redacted = _THOUGHT | {"content": "[redacted]"}
    thread = [_EARLIER[0], _THOUGHT, _EARLIER[1], _CHART]

    assert _left(thread, [redacted, _CHART]) == [redacted, _CHART]


@pytest.mark.parametrize(
    ("event", "row"),
    [
        (_text("a0"), []),
        (_call("k1", parentMessageId="a0"), []),
        (_draw("a0"), [_CHART | {"id": "a0"}]),
        (_text("a0"), [_said("a0", metadata={"m": 1})]),
    ],
    ids=["written to", "asking", "drawn over", "saved with more"],
)
def test_a_message_the_run_changed_opens_as_it_was_before(event: Any, row: Any) -> None:
    assert _left([_said("a0")], row, event) == [_said("a0")]


def test_a_message_whose_call_the_run_wrote_to_opens_as_it_was_before() -> None:
    asked = _asking("a0", "k0")
    more = _asking("a0", "k0", content="and more")

    assert _left([asked], [more], _call("k0")) == [asked]
    assert _left([asked], [], _call("k0")) == [asked]
    assert _left([asked], [more], _answer("r0", "k0")) == [more]


def test_the_runs_own_turn_opens_it_though_its_row_lacks_it() -> None:
    assert _left([_user("u0"), _user("u1")], [_user("u0")], echoed=[_user("u1")]) == [
        _user("u0"),
        _user("u1"),
    ]
    assert _left([_user("u0"), _user("u1")], [], echoed=[_user("u1")]) == [_user("u1")]


@pytest.mark.parametrize(
    ("added", "known"),
    [
        (_said("x"), False),
        (_said("made"), True),
        (_asking("k1", "k1"), True),
        (_said("u1"), True),
        (_CHART, True),
        (_HELPED, True),
    ],
    ids=["a message", "the run's text", "its call", "its turn", "a drawing", "a subagent's"],
)
def test_a_row_is_gone_by_alone_only_where_it_holds_a_message_the_run_knows_nothing_of(
    added: dict[str, Any], known: bool
) -> None:
    run = {"echoed": [_user("u1")]}

    left = _left([_user("u0")], [_user("u0"), added], _text("made"), _call("k1"), **run)

    assert left == ([_user("u0")] if known else None)


_PROMPT = {"id": "u5", "role": "user", "content": "never mind"}


def test_a_thought_a_prompt_or_nothing_follows_goes_with_the_message_before_it() -> None:
    thread = [*_EARLIER, _PROMPT, _THOUGHT]

    assert _left(thread, _EARLIER) == _EARLIER
    assert _left([*thread, _LATER[0]], [*_EARLIER, _LATER[0]]) == [*_EARLIER, _LATER[0]]
    assert _left([*thread, _LATER[0]], [_LATER[0]]) == [_LATER[0]]


def test_a_thought_stays_with_a_kept_message_though_the_prompt_after_it_went() -> None:
    thread = [*_EARLIER, _THOUGHT, _PROMPT]

    assert _left(thread, _EARLIER) == [*_EARLIER, _THOUGHT]


def test_a_drawing_goes_with_the_message_before_it_and_not_with_the_one_after() -> None:
    thread = [*_EARLIER, _CHART, _LATER[2]]

    assert _left(thread, _EARLIER) == [*_EARLIER, _CHART]
    assert _left(thread, [_EARLIER[0], _LATER[2]]) == [_EARLIER[0], _LATER[2]]


def test_a_thought_a_row_merely_lacks_stays_beside_the_turns_it_kept() -> None:
    followed = [*_EARLIER, _THOUGHT, _PROMPT]
    last = [*_EARLIER, _PROMPT, _THOUGHT]
    first = [_THOUGHT, _PROMPT, *_EARLIER]

    assert _left(followed, [*_EARLIER, _PROMPT]) == followed
    assert _left(last, [*_EARLIER, _PROMPT]) == last
    assert _left(first, [_PROMPT, *_EARLIER]) == first


@pytest.mark.parametrize(
    "lacked", [_CHART, _THOUGHT, _HELPED], ids=["a drawing", "a thought", "a subagent's"]
)
def test_an_emptied_row_shows_nothing_the_run_did_not_make(lacked: dict[str, Any]) -> None:
    drawn = _left([lacked, *_EARLIER, _NEW], [], echoed=[_NEW])
    beside = _left([_said("a0"), lacked], [], _text("a0"))

    assert drawn == [_NEW]
    assert beside == [_said("a0")]


@pytest.mark.parametrize(
    "added",
    [
        [{"role": "assistant", "content": "added"}],
        [{"id": None, "role": "assistant", "content": "added"}],
        [{"role": "assistant", "content": "added"}, {"role": "activity", "content": {}}],
    ],
    ids=["no id", "a null id", "a drawing after it"],
)
def test_a_message_a_host_adds_without_an_id_is_new_to_the_run(
    added: list[dict[str, Any]],
) -> None:
    # The draw names no message, so what the run names holds ``None``.
    assert _left(_EARLIER, [*_EARLIER, *added], _text("made"), _call("k1")) is None


def test_while_a_run_is_live_its_row_gives_back_only_the_files_it_holds_as_posted() -> None:
    both = {"id": "u8", "role": "user", "content": [_SEE, _image()]}
    only = {"id": "u2", "role": "user", "content": [_image()]}
    entry = ThreadBeforeRun.entry(TypeAdapter(list[Message]).validate_python([both, only, _NEW]))
    other = [m | {"content": [_image("b3RoZXI=")]} for m in (both, only)]
    log = _run(entry)

    assert [*entry["value"]["cut"]] == ["u8", "u2"]
    assert ThreadBeforeRun.read(log, [both, only], ended=False) == [both, only, _NEW]
    assert ThreadBeforeRun.read(log, other, ended=False) == [both | {"content": [_SEE]}, _NEW]
    assert ThreadBeforeRun.read(log, None, ended=False) == [both | {"content": [_SEE]}, _NEW]


def test_an_event_of_another_type_under_the_entrys_name_is_not_the_entry() -> None:
    entry = ThreadBeforeRun.entry([])

    assert ThreadBeforeRun.is_entry(entry)
    assert not ThreadBeforeRun.is_entry(entry | {"type": "SUBAGENT_STARTED"})
