from __future__ import annotations

import json
from typing import Any, NamedTuple

import pytest

from tests.agent.test_a_note_of_a_run_killed_before_its_save import _shape
from tests.agent.test_a_prompt_of_a_run_killed_before_its_save import (
    _copying,
    _ids,
    _sliding,
    _summarizing,
    _Thread,
    _thread,
)
from tests.agent.test_a_resume_keeps_the_stored_turns import _said
from tests.agent.test_agui_view import _drain, _post
from tests.agent.test_prompts_posted_together_to_a_killed_run import _Asker, _held
from tests.agent.test_resumed_history_through_the_view import _body, _user, _user_named

pytestmark = pytest.mark.django_db(transaction=True)

_M1, _M2, _EDIT = _user("m1", "m1"), _user("m2", "m2"), _user("m2", "m2 edited")
_N, _X, _Y = _user("n", "n"), _user("x", "x"), _user("y", "y")


class _Run(NamedTuple):
    name: str
    source: str | None
    posted: list[dict[str, Any]]
    killed: bool = True
    fails: bool = False


async def _play(name: str, runs: list[_Run], host: Any, *, saved: bool = False) -> _Thread:
    """A thread with two saved turns, then ``runs``, each killed unless ``saved``, then ``z``."""
    strategy, tool = host
    thread = await _thread(name, *([strategy()] if strategy else [None]), **_options(strategy))
    notes = [()] if tool else []
    await thread.turn("m1", notes=notes)
    await thread.turn("m2", source="m1", notes=notes)
    for run in runs:
        script = {"killed": run.killed and not saved, "fails": run.fails, "notes": notes}
        await thread.turn(run.name, source=run.source, posted=run.posted, **script)
    await thread.turn("z", source=runs[-1].name, notes=[])
    return thread


def _options(strategy: Any) -> dict[str, Any]:
    return {} if strategy else {"capabilities": []}


# A strategy and whether each run calls the tool whose long result makes it compact.
_HOSTS = pytest.mark.parametrize(
    "host",
    [
        (None, False),
        (_sliding, False),
        (_sliding, True),
        (lambda: _sliding(3), True),
        (_copying, True),
        (_summarizing, True),
    ],
    ids=["no-strategy", "not-run", "sliding", "sliding-3", "copying", "summarizing"],
)
_PLAIN = (None, False)
_FAILS = pytest.mark.parametrize("fails", [False, True], ids=["answered", "unanswered"])


@_FAILS
@pytest.mark.parametrize("whole", [False, True], ids=["prompts", "whole-thread"])
@_HOSTS
async def test_new_prompts_around_a_stored_one_are_stored_in_order(
    host: Any, whole: bool, fails: bool
) -> None:
    posted = [*([_M1] if whole else []), _N, _M2, _X]
    runs = [_Run("r0", "m1", posted, fails=fails)]

    killed = await _play("killed", runs, host)

    assert _ids(killed) == ["m1", "n", "m2", "x", "z"]
    assert _shape(killed.row) == _shape((await _play("saved", runs, host, saved=True)).row)


@pytest.mark.parametrize("again_fails", [False, True], ids=["answered", "unanswered"])
@_FAILS
@pytest.mark.parametrize("host", [_PLAIN, (_sliding, False)], ids=["no-strategy", "not-run"])
async def test_a_new_prompt_ahead_of_a_stored_one_stays_when_that_one_is_sent_again(
    host: Any, fails: bool, again_fails: bool
) -> None:
    runs = [_Run("r0", "m2", [_N, _M2], fails=fails), _Run("r1", "r0", [_M2], fails=again_fails)]

    killed = await _play("killed", runs, host)

    assert _ids(killed) == ["m1", "n", "m2", "z"]
    assert _shape(killed.row) == _shape((await _play("saved", runs, host, saved=True)).row)


@pytest.mark.parametrize("silent", ["", "r0", "r1", "r0 r1"])
@pytest.mark.parametrize("killed", [False, True], ids=["then-saved", "then-killed"])
@pytest.mark.parametrize(
    "then",
    [[_EDIT], [_EDIT, _X], [_M2], [_M2, _X]],
    ids=["edit", "edit-new", "same", "same-new"],
)
@pytest.mark.parametrize("first", [[_N], [_M1, _N]], ids=["new", "whole-thread"])
async def test_a_killed_turn_keeps_its_prompt_and_answer_when_a_prompt_it_never_had_is_sent(
    first: Any, then: Any, killed: bool, silent: str
) -> None:
    runs = [
        _Run("r0", "m1", first, fails="r0" in silent),
        _Run("r1", "r0", then, killed, fails="r1" in silent),
    ]

    thread = await _play("killed", runs, _PLAIN)

    turn = ["n", *([] if "r0" in silent else ["Answer 3."])]
    next_turn = [m["content"] for m in then] + ([] if "r1" in silent else ["Answer 4."])
    assert _said(thread.row) == ["m1", "Answer 1.", *turn, *next_turn, "z", "Answer 5."]


@pytest.mark.parametrize("killed", [False, True], ids=["then-saved", "then-killed"])
@pytest.mark.parametrize(
    ("then", "ids"),
    [
        ([_EDIT], ["m1", "m2", "z"]),
        ([_EDIT, _X], ["m1", "m2", "x", "z"]),
        ([_M2], ["m1", "m2", "z"]),
        ([_M2, _X], ["m1", "m2", "n", "x", "z"]),
        ([_X], ["m1", "m2", "n", "x", "z"]),
    ],
    ids=["edit", "edit-new", "same", "same-new", "new"],
)
async def test_a_killed_turn_after_a_stored_prompt_is_cut_only_where_a_saved_one_is(
    then: Any, ids: list[str], killed: bool
) -> None:
    runs = [_Run("r0", "m1", [_M1, _M2, _N]), _Run("r1", "r0", then, killed)]

    thread = await _play("killed", runs, _PLAIN)

    assert _ids(thread) == ids
    assert _shape(thread.row) == _shape((await _play("saved", runs, _PLAIN, saved=True)).row)


@pytest.mark.parametrize("silent", ["", "r0", "r1", "r0 r1"])
@pytest.mark.parametrize("killed", [False, True], ids=["then-saved", "then-killed"])
async def test_a_killed_turn_stays_ahead_of_the_new_prompt_after_it(
    killed: bool, silent: str
) -> None:
    """The turn stored since stays while the killed run that is resumed got no answer."""
    runs = [
        _Run("r0", "m1", [_N], fails="r0" in silent),
        _Run("r1", "r0", [_X], killed, fails="r1" in silent),
    ]

    thread = await _play("killed", runs, _PLAIN)

    since = ["m2", "Answer 2."] if ("r1" if killed else "r0") in silent else []
    turn = ["n", *([] if "r0" in silent else ["Answer 3."])]
    next_turn = ["x", *([] if "r1" in silent else ["Answer 4."])]
    assert _said(thread.row) == ["m1", "Answer 1.", *since, *turn, *next_turn, "z", "Answer 5."]


@pytest.mark.parametrize(
    "then",
    [[_M2], [_M2, _X], [_EDIT], [_EDIT, _X]],
    ids=["same", "same-new", "edit", "edit-new"],
)
@pytest.mark.parametrize(
    ("strategy", "fails"),
    [
        (_sliding, True),
        (_summarizing, True),
        (_copying, True),
        (lambda: _sliding(3), True),
        (lambda: _sliding(3), False),
    ],
    ids=["sliding", "summarizing", "copying", "sliding-3", "sliding-3-answered"],
)
@pytest.mark.parametrize("first", [[_N], [_M1, _N]], ids=["new", "whole-thread"])
async def test_a_tool_step_a_compaction_kept_stays_with_the_prompt_of_its_killed_run(
    first: Any, strategy: Any, fails: bool, then: Any
) -> None:
    runs = [_Run("r0", "m1", first, fails=True), _Run("r1", "r0", then, fails=fails)]

    thread = await _play("killed", runs, (strategy, True))

    step = ["call", "result"]
    turn = [*(m["content"] for m in then), *step, *([] if fails else ["Answer 8."])]
    end = ["z", f"Answer {len(thread.seen)}."]
    assert _said(thread.row) == ["m1", *step, "Answer 2.", "n", *step, *turn, *end]


@pytest.mark.parametrize("then", [[_M2], [_M2, _X]], ids=["same", "same-new"])
async def test_a_tools_message_a_compaction_removed_stays_with_the_prompt_of_its_killed_run(
    then: Any,
) -> None:
    thread = await _thread("noted", _sliding())
    await thread.turn("m1")
    await thread.turn("m2", source="m1")
    await thread.turn("r0", source="m1", posted=[_N], notes=[["a note"]], killed=True, fails=True)
    await thread.turn("r1", source="r0", posted=then, killed=True)

    await thread.turn("z", source="r1", notes=[])

    said = ["note" if isinstance(one, dict) else one for one in _said(thread.row)]
    asked = [message["content"] for message in then]
    assert said[4:-3] == ["n", "note", *asked, "call", "result"]


async def test_two_stored_prompts_sent_to_a_killed_run_that_never_had_them_go_after_its_own() -> (
    None
):
    thread = await _thread("retrier", _sliding(3))
    await thread.turn("m1")
    await thread.turn("m2", source="m1")
    await thread.turn("m3", source="m2")
    await thread.turn("r0", source="m1", posted=[_N], killed=True, fails=True)
    both = [_M2, _user("m3", "m3")]
    await thread.turn("r1", source="r0", posted=both, killed=True, fails=True)

    await thread.turn("z", source="r1", notes=[])

    step = ["call", "result"]
    turns = ["m1", *step, "Answer 2.", "n", *step, "m2", "m3", *step]
    assert _said(thread.row) == [*turns, "z", "Answer 11."]


@pytest.mark.parametrize("strategy", [_sliding, _summarizing], ids=["sliding", "summarizing"])
async def test_a_killed_prompt_that_followed_the_one_sent_again_stays_out_after_a_compaction(
    strategy: Any,
) -> None:
    runs = [_Run("r0", "m1", [_M1, _M2, _N], fails=True), _Run("r1", "r0", [_M2], fails=True)]

    thread = await _play("killed", runs, (strategy, True))

    assert _ids(thread) == ["m1", "m2", "z"]


@pytest.mark.parametrize("run_store", [True, False], ids=["run-store", "step-store"])
@pytest.mark.parametrize("text", ["b", "b edited"], ids=["same", "edited"])
async def test_the_first_prompt_of_a_thread_whose_every_run_was_killed_stays(
    text: str, run_store: bool
) -> None:
    options: dict[str, Any] = {} if run_store else {"run_store": None}
    thread = await _thread("newcomer", None, capabilities=[], **options)
    await thread.turn("r0", posted=[_user("a", "a"), _user("b", "b")], notes=[], killed=True)
    await thread.turn("r1", source="r0", posted=[_user("b", text)], notes=[], killed=True)

    await thread.turn("c", source="r1", notes=[])

    assert _said(thread.row) == ["a", text, "Answer 2.", "c", "Answer 3."]


@pytest.mark.parametrize("keep", [None, 1, 3])
@pytest.mark.parametrize("first", [[], [_user("m1", "m1 edited")]], ids=["new", "edit"])
@_FAILS
async def test_a_branch_of_a_killed_approval_keeps_its_new_prompt_and_its_edit(
    fails: bool, first: Any, keep: int | None
) -> None:
    asker = _Asker(await _user_named("asker"), keep, _held)
    await asker.waits()
    approval = {"interruptId": "int-c-ask", "status": "resolved", "payload": {"approved": True}}
    body = json.loads(_body([*first, _user("r0", "r0")], run_id="r0"))
    asker.begins(notes=[], killed=True, fails=fails)
    post = _post(json.dumps({**body, "resume": [approval]}).encode())
    await _drain(await asker._view(post, resume_from="m2"))
    asker.begins()

    await asker.turn("r1", source="r0", posted=[_N, _X], notes=[])
    await asker.turn("r2", source="r0", posted=[_Y, _user("x", "x edited")], notes=[], killed=True)
    await asker.turn("z", source="r2", notes=[])

    said = [first[0]["content"] if first else "m1", "Answer 1.", "m2", "call"]
    turn = {"r0", "result", *([] if fails else ["Answer 3."])}
    row = _said(asker.row)
    assert row[:4] == said
    assert set(row[4 : 4 + len(turn)]) == turn
    assert row[4 + len(turn) :] == ["y", "x edited", "Answer 5.", "z", "Answer 6."]
