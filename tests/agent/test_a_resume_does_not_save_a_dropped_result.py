from __future__ import annotations

from typing import Any

import pytest

from tests.agent.test_a_result_with_no_call import _delivers
from tests.agent.test_a_resume_keeps_the_stored_turns import _said
from tests.agent.test_a_resume_that_answers_a_browser_call import _asked_to_pick
from tests.agent.test_a_resume_that_answers_an_open_call import (
    _BROWSER,
    _PICKED,
    _asks,
    _exchange,
    _Purges,
)
from tests.agent.test_agui_view import _drain
from tests.agent.test_an_approval_posted_with_the_whole_thread import _MOUNTS
from tests.agent.test_kept_user_messages_are_stored_once import _PICKED as _CHOSEN
from tests.agent.test_resumed_history_through_the_view import (
    _frames,
    _user,
    _user_named,
)

pytestmark = pytest.mark.django_db(transaction=True)

_ASKED = _user("u1", "pick one")
_AND = _user("u2", "and")
_GONE = {"id": "gone-1", "role": "tool", "toolCallId": "c-gone", "content": "9"}
_each_mount = pytest.mark.parametrize("mount", ["steps", "both"])


async def _thread(mount: str) -> _Purges:
    """A thread whose run ``first`` looked, then asked the browser to pick."""
    thread = _Purges(await _user_named("picker"), _BROWSER, **_MOUNTS[mount])
    await thread.post("first", _ASKED)
    assert _said(thread.row) == ["pick one", "call", "result", "call"]
    return thread


def _round(call_id: str) -> list[dict[str, Any]]:
    """A call and its result, as messages of a thread."""
    answer = {"id": f"answers-{call_id}", "role": "tool", "toolCallId": call_id, "content": "ok"}
    return [_asks(call_id, "look", {}), answer]


def _results(row: list[dict[str, Any]]) -> list[str]:
    return [message["toolCallId"] for message in row if message["role"] == "tool"]


@pytest.mark.parametrize(
    "posted",
    [[_GONE, _PICKED, _AND], [_PICKED, _GONE, _AND], [_PICKED, _AND, _GONE]],
    ids=["first", "between", "last"],
)
@_each_mount
async def test_a_result_of_a_call_nobody_holds_is_not_saved(
    mount: str, posted: list[dict[str, Any]]
) -> None:
    thread = await _thread(mount)
    before = thread.row

    frames = await thread.post("second", *posted, source="first")

    assert frames[-1]["type"] == "RUN_FINISHED"
    assert thread.row[: len(before)] == before
    assert _results(thread.row) == ["c-look", "c-pick"]
    assert _said(thread.row[len(before) :]) == ["result", "and", "done"]
    assert thread.row[len(before)]["content"] == _PICKED["content"]


@_each_mount
async def test_the_stored_thread_posted_back_with_a_new_prompt_runs(mount: str) -> None:
    thread = await _thread(mount)
    await thread.post("second", _PICKED, _GONE, _AND, source="first")
    before = thread.row

    response = await thread.answered("third", *before, _user("u3", "go on"))

    assert response.status_code == 200
    assert _frames(await _drain(response))[-1]["type"] == "RUN_FINISHED"
    assert _said(thread.row) == [*_said(before), "go on", "done"]


@_each_mount
async def test_a_result_of_a_call_only_the_client_holds_is_not_saved(mount: str) -> None:
    thread = await _thread(mount)

    await thread.post("second", _asks("c-gone", "look", {}), _GONE, _AND, source="first")

    assert _results(thread.row) == ["c-look"]


@_each_mount
async def test_an_answer_sent_after_the_first_prompt_is_saved(mount: str) -> None:
    thread = await _thread(mount)

    await thread.post("second", _ASKED, _PICKED, _GONE, source="first")

    assert _exchange(thread.seen[-1]) == [("call", "c-pick", {}), ("result", "c-pick", "7")]
    assert _results(thread.row)[-1] == "c-pick"


@_each_mount
async def test_a_late_answer_to_a_call_the_thread_went_on_without_is_not_saved(mount: str) -> None:
    thread = await _thread(mount)
    await thread.post("second", _AND, source="first")
    before = thread.row
    assert "c-pick" not in str(before)

    await thread.post("third", _PICKED, _user("u3", "go on"), source="second")

    assert _said(thread.row) == [*_said(before), "go on", "done"]


async def test_a_second_answer_to_a_call_compacted_away_is_not_saved() -> None:
    thread = await _asked_to_pick(keep_user_messages=False)
    await thread.post([_CHOSEN], "fourth", source="third")
    await thread.turn("fifth", source="fourth", calls=2)
    before = thread.row
    assert _results(before) == ["picked"]

    again = {**_CHOSEN, "id": "picked-again", "content": "2"}
    await thread.post([again, _user("u6", "go on")], "sixth", source="fifth")

    assert "picked" not in str(thread.seen[-1])
    assert thread.row[: len(before)] == before
    assert _said(thread.row[len(before) :]) == ["go on", "answer 5"]


@_each_mount
async def test_results_in_activities_and_sub_agent_messages_stay_stored(mount: str) -> None:
    thread = await _thread(mount)
    tagged = [{**message, "subagentRunId": "child"} for message in _round("c-child")]
    stored = [_delivers(*_round("c-told")), *tagged]
    thread.store.rows["t1"].messages[1:1] = stored
    before = thread.row

    await thread.post("second", _PICKED, _GONE, _AND, source="first")

    assert thread.row[: len(before)] == before
    assert thread.row[1:4] == stored
    assert _said(thread.row[len(before) :]) == ["result", "and", "done"]


async def _holding_one(mount: str, *, at: int = -2) -> _Purges:
    """A thread that already stores such a result, just before its message ``at``."""
    thread = await _thread(mount)
    await thread.post("second", _PICKED, _AND, source="first")
    assert _said(thread.row[-2:]) == ["and", "done"]
    stored = thread.store.rows["t1"].messages
    stored.insert(stored.index(thread.row[at]), _GONE)
    return thread


@pytest.mark.parametrize(
    "posted",
    [[], [_GONE], [{**_GONE, "id": "gone-2"}]],
    ids=["left-out", "sent-again", "another"],
)
@_each_mount
async def test_a_thread_that_already_held_such_a_result_keeps_it(
    mount: str, posted: list[dict[str, Any]]
) -> None:
    thread = await _holding_one(mount)
    before = thread.row

    await thread.post("third", *posted, _user("u3", "go on"), source="second")

    assert thread.row[: len(before)] == before
    assert _said(thread.row[len(before) :]) == ["go on", "done"]


@pytest.mark.parametrize("sent", ["whole", "another"])
@_each_mount
async def test_asking_the_prompt_after_such_a_result_again_keeps_it(mount: str, sent: str) -> None:
    thread = await _holding_one(mount)
    before = thread.row
    posted = {"whole": before[:-1], "another": [{**_GONE, "id": "gone-2"}, _AND]}[sent]

    await thread.post("third", *posted, source="second")

    assert thread.row[:-1] == before[:-1]
    assert thread.row[-1]["content"] == "done"
    assert thread.row[-1]["id"] != before[-1]["id"]


@_each_mount
async def test_such_a_result_sent_again_with_the_prompt_before_it_stays_stored(mount: str) -> None:
    thread = await _holding_one(mount, at=-1)
    before = thread.row

    await thread.post("third", *before[:-1], source="second")

    assert thread.row[:-1] == before[:-1]
    assert thread.row[-1]["id"] != before[-1]["id"]


async def test_a_new_result_under_the_id_of_a_stored_one_is_not_saved() -> None:
    thread = await _holding_one("steps", at=-1)

    other = {**_GONE, "toolCallId": "c-other"}
    await thread.post("third", _AND, other, source="second")

    assert _results(thread.row) == ["c-look", "c-pick"]
