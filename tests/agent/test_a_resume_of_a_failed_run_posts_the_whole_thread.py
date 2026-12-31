from __future__ import annotations

from typing import Any

import pytest
from django.test import override_settings
from pydantic_ai.capabilities import CompactionThreshold
from pydantic_ai_harness.compaction import SlidingWindowCompaction

from tests.agent.test_a_resume_that_answers_an_open_call import _asks
from tests.agent.test_an_answer_to_a_killed_runs_question import (
    _LOOK,
    _Asks,
    _each_mount,
    _ended,
    _read,
)
from tests.agent.test_resumed_history_through_the_view import _user, _user_named

pytestmark = pytest.mark.django_db(transaction=True)


@_each_mount
async def test_a_result_a_compaction_left_out_is_not_a_new_answer(runs: bool) -> None:
    compacts = [SlidingWindowCompaction(keep_messages=2), CompactionThreshold(tokens=60)]
    thread = _Asks(await _user_named("asked"), _LOOK, runs=runs, capabilities=compacts)
    thread.script += ["done one", "two " * 80, "three " * 80, "FAIL"]
    await thread.post("r0", _user("u1", "a " * 50))
    await thread.post("r1", _user("u2", "b " * 50), source="r0")
    await thread.post("r2", _user("u3", "c " * 50), source="r1")
    assert await _ended(thread, "r3", _user("u4", "d"), source="r2") == "RUN_ERROR"
    whole = await thread.stored()
    assert [m["role"] for m in whole].count("tool") == 1

    ended = await _ended(thread, "r4", *whole, _user("u5", "e"), source="r3")

    assert ended == "RUN_FINISHED"
    assert _read(thread.seen[-1]) == []


def _delegated() -> list[dict[str, Any]]:
    """The messages a sub-agent's tagged events built, which are no part of the history."""
    asks = {**_asks("c-sub", "look", {}), "subagentRunId": "sub"}
    told = {"id": "sub-told", "role": "tool", "toolCallId": "c-sub", "content": "x"}
    return [asks, {**told, "subagentRunId": "sub"}]


@pytest.mark.parametrize("at", [1, None], ids=["ahead-of-the-reply", "after-the-last-reply"])
async def test_a_sub_agents_result_is_not_an_answer(at: int | None) -> None:
    thread = _Asks(await _user_named("asked"))
    thread.script = ["one", "FAIL"]
    await thread.post("r0", _user("u1", "a"))
    await thread.post("r1", _user("u2", "b"), source="r0")
    whole = await thread.stored()
    assert [m["role"] for m in whole] == ["user", "assistant", "user"]
    cut = len(whole) if at is None else at

    posted = [*whole[:cut], *_delegated(), *whole[cut:], _user("u3", "c")]
    ended = await _ended(thread, "r2", *posted, source="r1")

    assert ended == "RUN_FINISHED"


async def test_an_old_result_ahead_of_a_reply_that_is_a_file_is_not_an_answer() -> None:
    file = {
        "id": "file-1",
        "role": "activity",
        "activityType": "pydantic_ai_file",
        "content": {"url": "data:image/png;base64,iVBORw0KGgo=", "media_type": "image/png"},
    }
    result = {"id": "told-old", "role": "tool", "toolCallId": "c-old", "content": "7"}
    posted = [_user("u1", "a"), _asks("c-old", "look", {}), result, file, _user("u3", "c")]
    with override_settings(DJANGO_AG_UI={"PRESERVE_FILE_DATA": True}):
        thread = _Asks(await _user_named("asked"))
    thread.script = ["one", "FAIL"]
    await thread.post("r0", _user("u1", "a"))
    await thread.post("r1", _user("u2", "b"), source="r0")

    assert await _ended(thread, "r2", *posted, source="r1") == "RUN_FINISHED"


async def test_a_new_result_for_a_call_the_history_lacks_is_still_not_found() -> None:
    thread = _Asks(await _user_named("asked"))
    thread.script = ["one", "FAIL"]
    await thread.post("r0", _user("u1", "a"))
    await thread.post("r1", _user("u2", "b"), source="r0")
    result = {"id": "told-new", "role": "tool", "toolCallId": "c-new", "content": "7"}

    posted = [*await thread.stored(), _asks("c-new", "look", {}), result]

    assert await _ended(thread, "r2", *posted, source="r1") == 404
