from __future__ import annotations

from typing import Any

import pytest

from tests.agent.test_a_prompt_edited_in_a_run_killed_before_its_save import _KEEPS, _two_turns
from tests.agent.test_a_prompt_of_a_run_killed_before_its_save import (
    _STRATEGIES,
    _asked,
    _copying,
    _sliding,
    _summarizing,
    _Thread,
    _thread,
)
from tests.agent.test_a_resume_keeps_the_stored_turns import _said
from tests.agent.test_resumed_history_through_the_view import _user

pytestmark = pytest.mark.django_db(transaction=True)


async def _posted_three_times(
    strategy: Any, keep: int | None, *, killed: bool, again: str = "m2", root: bool = False
) -> _Thread:
    """``m1`` answered, ``m2`` posted, then twice more as ``again``, and ``m5`` after them."""
    options = {"capabilities": []} if keep is None else {}
    thread = await _thread(f"repeater-{killed}", strategy(keep or 1), **options)
    await thread.turn("m1", notes=[])
    posted = [*thread.row, _user("m2", "m2")] if root else [_user("m2", "m2")]
    await thread.turn("m2", source=None if root else "m1", posted=posted, killed=killed)
    taken = "m2"
    for name in ("m3", "m4"):
        try:
            await thread.turn(name, source=taken, posted=[_user("m2", again)], killed=killed)
        except AssertionError:
            break
        taken = name if killed or thread.seen[-1][-1].run_id == name else taken
    await thread.turn("m5", source=taken, notes=[])
    return thread


@_KEEPS
@_STRATEGIES
@pytest.mark.parametrize("root", [False, True], ids=["resumed", "whole-thread"])
async def test_a_prompt_posted_again_to_two_killed_runs_keeps_the_turns_before_it(
    strategy: Any, keep: int | None, root: bool
) -> None:
    thread = await _posted_three_times(strategy, keep, killed=True, root=root)

    assert _asked(thread) == [("m1", "m1"), ("m2", "m2"), ("m5", "m5")]
    assert _said(thread.row)[:3] == ["m1", "Answer 1.", "m2"]
    assert [call["id"] for m in thread.row for call in m.get("toolCalls") or ()] == ["c3"]


@_KEEPS
@_STRATEGIES
async def test_saved_runs_posted_one_prompt_again_store_the_same_prompts(
    strategy: Any, keep: int | None
) -> None:
    saved = await _posted_three_times(strategy, keep, killed=False)
    killed = await _posted_three_times(strategy, keep, killed=True)

    assert _asked(saved) == _asked(killed) == [("m1", "m1"), ("m2", "m2"), ("m5", "m5")]


@_KEEPS
@_STRATEGIES
async def test_a_prompt_edited_in_two_killed_runs_keeps_the_turns_before_it(
    strategy: Any, keep: int | None
) -> None:
    thread = await _posted_three_times(strategy, keep, killed=True, again="edited")

    assert _asked(thread) == [("m1", "m1"), ("m2", "edited"), ("m5", "m5")]
    assert "Answer 1." in _said(thread.row)


@_KEEPS
@_STRATEGIES
async def test_a_prompt_posted_again_drops_the_killed_turn_that_followed_it(
    strategy: Any, keep: int | None
) -> None:
    thread = await _two_turns("backtracker", strategy, keep)
    await thread.turn("m3", source="m2", killed=True, notes=[])
    await thread.turn("m4", source="m3", killed=True, notes=[])

    await thread.turn("m5", source="m4", posted=[_user("m3", "m3")], killed=True)
    await thread.turn("m6", source="m5", notes=[])

    names = [name for name, _ in _asked(thread)]
    assert names[:3] == ["m1", "m2", "m3"] and names[-1] == "m6"
    assert ("m4" in names) is ("m4" in str(thread.seen[-1]))


@_STRATEGIES
async def test_a_saved_edit_still_drops_what_followed_it(strategy: Any) -> None:
    thread = await _two_turns("editor", strategy, keep=50)
    await thread.turn("m3", source="m2", notes=[])
    await thread.turn("m4", source="m3", posted=[_user("m2", "edited")], notes=[])

    await thread.turn("m5", source="m4", notes=[])

    assert _asked(thread) == [("m1", "m1"), ("m2", "edited"), ("m5", "m5")]
    assert _said(thread.row) == ["m1", "Answer 1.", "edited", "Answer 4.", "m5", "Answer 5."]


@pytest.mark.parametrize("strategy", [lambda: _copying(1), lambda: _sliding(3)])
async def test_an_edit_saved_before_the_killed_runs_is_not_undone(strategy: Any) -> None:
    thread = await _two_turns("undoer", strategy=lambda _keep: strategy())
    await thread.turn("m3", source="m2", posted=[_user("m1", "edited")], notes=[])
    before = thread.row
    await thread.turn("m4", source="m3", killed=True)
    for name, source in (("m5", "m4"), ("m6", "m5")):
        await thread.turn(name, source=source, posted=[_user("m4", "m4")], killed=True)

    await thread.turn("m7", source="m6", notes=[])

    assert thread.row[: len(before)] == before
    assert _asked(thread) == [("m1", "edited"), ("m4", "m4"), ("m7", "m7")]


@pytest.mark.parametrize("fails", [False, True], ids=["answered", "unanswered"])
async def test_a_killed_branch_of_an_older_run_keeps_later_turns_only_if_unanswered(
    fails: bool,
) -> None:
    thread = await _two_turns("brancher", keep=None)
    await thread.turn("m3", source="m1", killed=True, notes=[], fails=fails)

    await thread.turn("m4", source="m3", notes=[])

    names = [name for name, _ in _asked(thread)]
    assert names == (["m1", "m2", "m3", "m4"] if fails else ["m1", "m3", "m4"])

    await thread.turn("m5", source="m4", notes=[])

    assert [name for name, _ in _asked(thread)] == [*names, "m5"]


async def test_a_resume_of_a_run_the_thread_holds_drops_the_turns_after_it() -> None:
    thread = await _two_turns("holder", keep=None)
    await thread.turn("m3", source="m2", notes=[])

    await thread.turn("m4", source="m2", notes=[])

    assert [name for name, _ in _asked(thread)] == ["m1", "m2", "m4"]


async def test_a_resume_of_a_saved_run_that_was_cut_drops_the_turns_it_never_had() -> None:
    thread = await _two_turns("returner", keep=None)
    await thread.turn("m3", source="m1", notes=[])
    assert [name for name, _ in _asked(thread)] == ["m1", "m3"]

    await thread.turn("m4", source="m2", notes=[])

    assert [name for name, _ in _asked(thread)] == ["m1", "m2", "m4"]


@pytest.mark.parametrize("again", ["m2", "edited"])
@pytest.mark.parametrize(("strategy", "keep"), [(_sliding, 3), (_copying, 1), (_copying, 3)])
async def test_a_saved_prompt_posted_again_to_unanswered_runs_keeps_the_turns_before_it(
    strategy: Any, keep: int, again: str
) -> None:
    thread = await _thread("retrier", strategy(keep))
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1")
    for name, source, said in (("m3", "m2", "m2"), ("m4", "m3", again)):
        posted = [_user("m2", said)]
        await thread.turn(name, source=source, posted=posted, killed=True, fails=True)

    await thread.turn("m5", source="m4", notes=[])

    assert _asked(thread) == [("m1", "m1"), ("m2", again), ("m5", "m5")]


async def test_a_resume_of_an_older_run_takes_the_prompt_as_that_run_was_sent_it() -> None:
    thread = await _thread("rewinder", _sliding(3))
    await thread.turn("m1", notes=[])
    posted = [_user("m2", "m2"), _user("m1", "first edit")]
    await thread.turn("m2", source="m1", posted=posted, notes=[])
    posted = [_user("m1", "second edit"), _user("m3", "m3")]
    await thread.turn("m3", source="m2", posted=posted, notes=[])

    await thread.turn("m4", source="m2", notes=[])

    assert ("m1", "first edit") in _asked(thread)


@_KEEPS
@_STRATEGIES
async def test_a_saved_run_that_was_posted_nothing_is_stored_once(
    strategy: Any, keep: int | None
) -> None:
    thread = await _two_turns("poster", strategy, keep)
    await thread.turn("m3", source="m2", fails=True, notes=[])
    await thread.turn("answers-m3", source="m3", posted=[], notes=[])
    await thread.turn("m4", source="answers-m3", killed=True, notes=[])
    thread.runs.reads.clear()

    await thread.turn("m5", source="m4", notes=[])

    assert _said(thread.row).count("Answer 4.") == 1
    # The start of each log, and the rest of the one whose run the thread lacks.
    assert thread.runs.reads == [("m4", 2), ("m4", None), ("answers-m3", 2)]


@pytest.mark.parametrize("strategy", [_sliding, _summarizing])
async def test_a_prompt_the_compaction_lost_keeps_the_turn_after_it_when_asked_again(
    strategy: Any,
) -> None:
    thread = await _two_turns("forgetful", strategy, 5)
    await thread.turn("m3", source="m2", killed=True)
    await thread.turn("m4", source="m3", killed=True)

    await thread.turn("m5", source="m4", posted=[_user("m3", "m3")], killed=True)
    await thread.turn("m6", source="m5")

    assert [name for name, _ in _asked(thread)] == ["m1", "m2", "m4", "m3", "m6"]
    assert "Answer 6." in _said(thread.row)


async def test_unanswered_runs_that_called_a_tool_store_each_step_once() -> None:
    rows = []
    for killed in (False, True):
        thread = await _thread(f"caller-{killed}", _copying(1))
        await thread.turn("m1", notes=[])
        await thread.turn("m2", source="m1")
        await thread.turn("m3", source="m2", posted=[_user("m2", "m2")], killed=killed, fails=True)
        await thread.turn("m4", source="m3", killed=killed, fails=True)
        await thread.turn("m5", source="m4", notes=[])
        rows.append([message["role"] for message in thread.row])

    assert rows[0] == rows[1]
