from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from typing import Any

import pytest
from django.utils import timezone
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.models.stored_thread_run import StoredThreadRun
from pydantic_ai.exceptions import CallDeferred
from pydantic_ai.messages import ModelMessage, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall

from tests.agent.replay.killed_worker import KilledWorker
from tests.agent.test_a_resume_keeps_the_stored_turns import _said
from tests.agent.test_a_resume_that_answers_an_open_call import (
    _APPROVED,
    _BROWSER,
    _PICKED,
    _PURGE,
    _answer,
    _asks,
    _Purges,
)
from tests.agent.test_agui_view import _drain
from tests.agent.test_park_run import _interleaved
from tests.agent.test_resumed_history_through_the_view import _frames, _user, _user_named

pytestmark = pytest.mark.django_db(transaction=True)

_LOOK = ("look", {}, "c-look")
_QUESTION = ("ask", {}, "c-ask")
_ANSWER = {"id": "told-1", "role": "tool", "toolCallId": "c-ask", "content": "blue"}
_DENIED = _answer("c-purge", approved=False, reason="keep them")

_each_shape = pytest.mark.parametrize("ahead", [(), (_LOOK,)], ids=["first-step", "after-a-step"])
_each_mount = pytest.mark.parametrize("runs", [True, False], ids=["run-store", "no-run-store"])
_each_answer = pytest.mark.parametrize(
    ("call", "messages", "answers", "told", "ran"),
    [
        pytest.param(_QUESTION, [_ANSWER], [], "blue", [], id="answer"),
        pytest.param(_PURGE, [], [_APPROVED], "purged old", ["old"], id="approval"),
        pytest.param(_PURGE, [], [_DENIED], "keep them", [], id="denial"),
        pytest.param(_BROWSER, [_PICKED], [], "7", [], id="browser"),
    ],
)


def _ask() -> str:
    raise CallDeferred(kind="question")


class _Asks(_Purges):
    """A thread on a worker that can be killed, whose model makes one call a step, then answers.

    A step that is text is the reply, or ``"FAIL"`` for a model that is down."""

    def __init__(self, user: Any, *calls: Any, runs: bool = True, **options: Any) -> None:
        self.worker = KilledWorker()
        stores = {
            "step_store": self.worker.steps,
            "conversation_store": self.worker.conversations,
            "run_store": self.worker.runs if runs else None,
        }
        super().__init__(user, **{**stores, **options})
        self.options["toolsets"][0].add_function(_ask, name="ask")
        self.user = user
        self.script = [[call] for call in calls]

    async def _stream(self, messages: list[ModelMessage], _info: Any) -> Any:
        self.seen.append(list(messages))
        if not self.script:
            yield "done"
            return
        step = self.script.pop(0)
        if step == "FAIL":
            raise RuntimeError("provider down")
        if isinstance(step, str):
            yield step
            return
        for index, (name, args, call_id) in enumerate(step):
            yield {
                index: DeltaToolCall(name=name, json_args=json.dumps(args), tool_call_id=call_id)
            }

    async def killed(self, run_id: str, *messages: Any, **options: Any) -> list[dict[str, Any]]:
        """Run ``run_id`` on a worker that dies as the run ends: its claim is left to run out."""
        self.worker.killed = True
        frames = await self.post(run_id, *messages, **options)
        self.worker.killed = False
        return frames

    async def stored(self) -> list[dict[str, Any]]:
        request = type("Request", (), {"user": self.user})()
        held = await self.worker.conversations.load("t1", request=request)
        return [m for m in held.messages if m["role"] != "activity"]


async def _killed(*calls: Any, **options: Any) -> _Asks:
    """A thread whose run ``first`` asked the last of ``calls`` and was killed as it ended."""
    thread = _Asks(await _user_named("asked"), *calls, **options)
    frames = await thread.killed("first", _user("u1", "purge it"))
    assert frames[-1]["type"] == "RUN_FINISHED"
    assert thread.ran == []
    return thread


def _read(messages: list[ModelMessage]) -> list[tuple[str, str]]:
    """The calls and results the model reads, a result with what it says."""
    return [
        ("call", p.tool_call_id)
        if isinstance(p, ToolCallPart)
        else (p.tool_call_id, "ok" if p.tool_call_id == "c-look" else str(p.content))
        for message in messages
        for p in message.parts
        if isinstance(p, ToolCallPart | ToolReturnPart)
    ]


async def _ended(thread: _Asks, run_id: str, *messages: Any, **options: Any) -> Any:
    """How ``run_id`` ended, or the status that refused it."""
    response = await thread.answered(run_id, *messages, **options)
    if not response.streaming:
        return response.status_code
    return _frames(await _drain(response))[-1]["type"]


@pytest.mark.parametrize(
    ("call", "interrupts"),
    [(_QUESTION, []), (_PURGE, ["int-c-purge"]), (_BROWSER, [])],
    ids=["question", "approval", "browser"],
)
async def test_a_client_has_the_whole_question_before_the_end_of_its_run_is_recorded(
    call: Any, interrupts: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _Asks(await _user_named("asked"), call)
    finish, goes = DefaultRunStore.finish, asyncio.Event()

    async def late(self: DefaultRunStore, *args: Any, **options: Any) -> bool:
        await goes.wait()
        return await finish(self, *args, **options)

    monkeypatch.setattr(DefaultRunStore, "finish", late)
    response = await thread.answered("first", _user("u1", "purge it"))
    seen: list[dict[str, Any]] = []
    async for chunk in response.streaming_content:
        seen += _frames(chunk.decode())
        if seen and seen[-1]["type"] == "RUN_FINISHED":
            break
    state = await StoredThreadRun.objects.aget(thread_id="t1")

    assert (state.status, state.active_run_id, state.waiting) == ("running", "first", None)
    types = [frame["type"] for frame in seen]
    assert types[-4:] == ["TOOL_CALL_START", "TOOL_CALL_ARGS", "TOOL_CALL_END", "RUN_FINISHED"]
    outcome = seen[-1].get("outcome") or {}
    assert [one["id"] for one in outcome.get("interrupts", ())] == interrupts
    goes.set()
    # The run's end is written by a task of its own, which must not outlast the test.
    await _drain(response)
    async with asyncio.timeout(10):
        while others := asyncio.all_tasks() - {asyncio.current_task()}:
            await asyncio.wait(others)
    await state.arefresh_from_db()
    assert state.active_run_id is None


@_each_mount
@_each_shape
@_each_answer
async def test_it_is_answered_by_a_resume_and_the_run_goes_on(
    call: Any, messages: Any, answers: Any, told: str, ran: list[str], ahead: Any, runs: bool
) -> None:
    thread = await _killed(*ahead, call, runs=runs)

    frames = await thread.post("second", *messages, answers=answers, source="first")

    assert frames[-1]["type"] == "RUN_FINISHED"
    looked = [("call", "c-look"), ("c-look", "ok")] if ahead else []
    assert _read(thread.seen[-1]) == [*looked, ("call", call[2]), (call[2], told)]
    assert thread.ran == ran
    before = ["call", "result"] if ahead else []
    assert _said(await thread.stored()) == ["purge it", *before, "call", "result", "done"]


@_each_shape
async def test_of_two_answers_both_read_before_either_runs_one_is_taken(
    ahead: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = await _killed(*ahead, _QUESTION)
    requests, ended = len(thread.seen), []

    async def overtake(*_args: Any) -> None:
        ended.append(await _ended(thread, "inner", _ANSWER, source="first"))

    _interleaved(monkeypatch, "outer", overtake)
    ended.append(await _ended(thread, "outer", _ANSWER, source="first"))

    assert ended == ["RUN_FINISHED", 404]
    assert len(thread.seen) == requests + 1
    assert (await StoredThreadRun.objects.aget(thread_id="t1")).active_run_id is None


async def test_an_answer_overtaken_by_a_run_that_failed_at_once_is_still_taken(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    thread = await _killed(_QUESTION)
    ended: list[Any] = []

    async def overtake(*_args: Any) -> None:
        thread.script = ["FAIL"]
        ended.append(await _ended(thread, "inner", _ANSWER, source="first"))

    _interleaved(monkeypatch, "outer", overtake)
    ended.append(await _ended(thread, "outer", _ANSWER, source="first"))

    assert ended == ["RUN_ERROR", "RUN_FINISHED"]


@pytest.mark.parametrize("source", ["first", "second"])
async def test_an_answer_after_a_run_killed_at_its_first_request_is_taken(source: str) -> None:
    thread = await _killed(_QUESTION)
    thread.script = ["FAIL"]
    await thread.killed("second", _ANSWER, source="first")
    lapsed = timezone.now() - timedelta(seconds=1)
    await StoredThreadRun.objects.aupdate(lease_expires_at=lapsed)

    assert await _ended(thread, "third", _ANSWER, source=source) == "RUN_FINISHED"

    assert _read(thread.seen[-1]) == [("call", "c-ask"), ("c-ask", "blue")]


async def test_a_run_sent_again_with_the_answer_it_already_holds_goes_on() -> None:
    thread = await _killed(_QUESTION)
    thread.script = ["FAIL"]
    await thread.post("second", _ANSWER, source="first")
    await thread.post("third", _user("u2", "go on"), source="second")
    again = [_user("u1", "purge it"), _asks("c-ask", "ask", {}), _ANSWER, _user("u3", "again")]

    assert await _ended(thread, "fourth", *again, source="second") == "RUN_FINISHED"


async def test_a_late_result_of_a_browser_call_goes_on_from_the_run_that_made_it() -> None:
    thread = _Asks(await _user_named("asked"), _BROWSER)
    await thread.post("first", _user("u1", "pick"))
    await thread.post("second", _PICKED, source="first")

    assert await _ended(thread, "third", _PICKED, source="first") == "RUN_FINISHED"

    assert _read(thread.seen[-1]) == [("call", "c-pick"), ("c-pick", "7")]


async def test_a_step_store_that_fails_at_that_check_leaves_the_thread_free(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    thread = await _killed(_QUESTION)

    async def down(*_args: Any) -> bool:
        raise OSError("the database is down")

    monkeypatch.setattr("django_ag_ui.agent.django_agui_view.replied_since", down)
    with pytest.raises(OSError, match="the database is down"):
        await thread.answered("second", _ANSWER, source="first")

    assert (await StoredThreadRun.objects.aget(thread_id="t1")).active_run_id is None


async def test_without_a_run_store_an_answer_sent_again_is_taken_again() -> None:
    thread = await _killed(_QUESTION, runs=False)

    ended = [await _ended(thread, run_id, _ANSWER, source="first") for run_id in ("a", "b")]

    assert ended == ["RUN_FINISHED", "RUN_FINISHED"]
