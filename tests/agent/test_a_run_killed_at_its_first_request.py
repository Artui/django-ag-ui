from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import pytest
from django.test import AsyncRequestFactory
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from pydantic_ai_harness.step_persistence import ContinuableSnapshot

from django_ag_ui.agent.runs_view import RunsView
from tests.agent.replay.step import Step
from tests.agent.test_a_killed_run_is_read_from_its_log import _Played, _posted
from tests.agent.test_agui_view import _drain
from tests.agent.test_an_answer_to_a_killed_runs_question import _LOOK, _Asks
from tests.agent.test_resumed_history_through_the_view import _user, _user_named

pytestmark = pytest.mark.django_db(transaction=True)

_LOGS = pytest.mark.parametrize("logs", [True, False], ids=["run-store", "no-run-store"])
_KEEPS = pytest.mark.parametrize("keep", [None, 2], ids=["no-window", "window"])


@_KEEPS
@_LOGS
@pytest.mark.parametrize(
    ("runs", "stored"),
    [
        pytest.param(
            [("r1", "r0", "u2", "FAIL KILLED"), ("r2", "r1", "u3", "Done")],
            "u1 A0 u2 u3 Done",
            id="one-prompt",
        ),
        pytest.param(
            [
                ("r1", "r0", "u2", "A1"),
                ("r2", "r1", "n0 u2", "FAIL KILLED"),
                ("r3", "r2", "u4", "Done"),
            ],
            "u1 A0 n0 u2 u4 Done",
            id="a-prompt-ahead-of-one-sent-again",
        ),
        pytest.param(
            [
                ("r1", "r0", "u2", "FAIL KILLED"),
                ("r2", "r1", "u3", "FAIL KILLED"),
                ("r3", "r2", "u4", "Done"),
            ],
            "u1 A0 u2 u3 u4 Done",
            id="two-in-a-row",
        ),
        pytest.param(
            [("r1", "r0", "u1*", "FAIL KILLED"), ("r2", "r1", "u3", "Done")],
            "u1* u3 Done",
            id="an-edit",
        ),
    ],
)
async def test_its_prompt_is_in_the_thread_after_the_next_message(
    runs: list[tuple[str, str | None, str, str]], stored: str, keep: int | None, logs: bool
) -> None:
    played = _Played(keep=keep, logs=logs)
    await played.run("r0", None, "u1", "A0")

    for run in runs:
        await played.run(*run)

    assert played.told() == stored


@_LOGS
async def test_the_first_prompt_of_a_thread_is_kept_too(logs: bool) -> None:
    played = _Played(logs=logs)
    await played.run("r0", None, "u1", "FAIL KILLED")

    await played.run("r1", "r0", "u2", "Done")

    assert played.told() == "u1 u2 Done"


@pytest.mark.parametrize("end", ["A2 KILLED", "FAIL KILLED"], ids=["in-its-answer", "at-once"])
@_LOGS
async def test_two_branches_of_a_run_that_answered_keep_the_question_and_its_answer(
    logs: bool, end: str
) -> None:
    both = []
    for kills in (True, False):
        played = _Played(kills=kills, logs=logs)
        await played.run("w", None, "m1", "ask")
        await played.run("r0", "w", "m1* w-c1?", "FAIL KILLED")
        await played.run("r1", "r0", "n x", "A1")
        await played.run("r2", "r0", "y x*", end)
        await played.run("r3", "r2", "z", "Done")
        both.append(played.told())

    said = "A2 " if "A2" in end else ""
    assert both == [f"m1* w-c1 =w-c1 y x* {said}z Done"] * 2


async def test_a_later_prompt_sent_again_alone_still_leaves_nothing_to_resume() -> None:
    played = _Played()
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "A1")
    await played.run("r2", None, "u2", "FAIL KILLED")

    step = Step("r3", "r2", "", [_posted("r3", "u3")], whole=False, script=["Done"], killed=False)
    outcome = await played._player.run(step, kills=True)

    assert outcome["passed"] == ["r2"]
    assert [m["content"] for m in outcome["left"]][:3] == ["u1", "A0", "u2"]


async def test_a_run_goes_on_where_its_first_request_is_not_stored(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    played = _Played()
    save = DefaultStepStore.save_snapshot

    async def once_replied(self: DefaultStepStore, snapshot: ContinuableSnapshot) -> None:
        if snapshot.step_index == 0:
            raise OSError("the disk is full")
        await save(self, snapshot)

    monkeypatch.setattr(DefaultStepStore, "save_snapshot", once_replied)
    with caplog.at_level(logging.ERROR, logger="django_ag_ui"):
        await played.run("r0", None, "u1", "note A0")

    assert played.told() == "u1 r0-c1 =r0-c1 A0"
    assert "the request of run r0 was not stored" in caplog.text


async def test_a_run_of_several_steps_stores_one_snapshot_more_than_its_steps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    thread = _Asks(await _user_named("asked"))
    thread.script = [[_LOOK], [("look", {}, "c-again")], "done"]
    save, stored = DefaultStepStore.save_snapshot, []

    async def counted(self: DefaultStepStore, snapshot: ContinuableSnapshot) -> None:
        stored.append(snapshot.step_index)
        await save(self, snapshot)

    monkeypatch.setattr(DefaultStepStore, "save_snapshot", counted)
    await thread.post("first", _user("u1", "look twice"))

    # The request's, then one for each of the three steps.
    assert stored == [0, 1, 2, 3]


async def _listed(thread: _Asks) -> list[tuple[str, bool, str | None]]:
    """What ``runs/`` says of each run: whether it can go on, and the prompt it names it by."""
    request = AsyncRequestFactory().get("/")
    view = RunsView(DefaultStepStore, get_user=lambda _request: thread.user, csrf_exempt=True)
    request.user = thread.user
    rows = json.loads((await view(request)).content)["runs"]
    return [(row["run_id"], row["continuable"], row["preview"]) for row in rows]


async def test_a_run_that_failed_before_its_first_reply_is_listed_as_continuable() -> None:
    thread = _Asks(await _user_named("asked"))
    thread.script = ["FAIL"]

    await thread.post("first", _user("u1", "look twice"))

    assert await _listed(thread) == [("first", True, "look twice")]


async def test_so_is_a_run_still_waiting_for_its_first_reply() -> None:
    goes, asked = asyncio.Event(), asyncio.Event()

    class _Slow(_Asks):
        async def _stream(self, messages: Any, info: Any) -> Any:
            asked.set()
            await goes.wait()
            yield "done"

    thread = _Slow(await _user_named("asked"))
    response = await thread.answered("first", _user("u1", "look twice"))
    drained = asyncio.create_task(_drain(response))
    await asyncio.wait_for(asked.wait(), 5)

    assert await _listed(thread) == [("first", True, "look twice")]
    goes.set()
    await drained
