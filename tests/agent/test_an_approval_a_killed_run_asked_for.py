from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

import pytest
from django.utils import timezone
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_inbound_queue import DefaultInboundQueue
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models.stored_thread_run import StoredThreadRun
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus

from tests.agent.test_a_resume_that_answers_an_open_call import _APPROVED, _PICKED, _PURGE, _asks
from tests.agent.test_agui_view import _drain
from tests.agent.test_an_answer_to_a_killed_runs_question import (
    _ANSWER,
    _DENIED,
    _LOOK,
    _QUESTION,
    _Asks,
    _each_shape,
    _killed,
    _read,
)
from tests.agent.test_an_approval_runs_its_call_once import _Starts
from tests.agent.test_park_run import _DELETE_ARGS, _Calls, _interleaved
from tests.agent.test_queued_browser_start import _parked_on_queue, _resume_on
from tests.agent.test_resumed_history_through_the_view import _frames, _user, _user_named
from tests.authed_request_factory import authenticated_user
from tests.delete_only_the_conversation import delete_only_the_conversation

pytestmark = pytest.mark.django_db(transaction=True)

_POSTED = [_user("u1", "purge it"), _asks("c-purge", "purge", {"target": "old"})]
_each_way = pytest.mark.parametrize("way", ["posted", "resumed"])
_each_answer = pytest.mark.parametrize("answer", [_APPROVED, _DENIED], ids=["approval", "denial"])


async def _send(thread: _Asks, run_id: str, way: str, answer: Any = _APPROVED, **o: Any) -> Any:
    """How the run that ``answer`` starts ended, or the status that refused it."""
    messages, source = ([], "first") if way == "resumed" else (_POSTED, None)
    response = await thread.answered(run_id, *messages, answers=[answer], source=source, **o)
    return _frames(await _drain(response))[-1]["type"] if response.streaming else _refused(response)


def _refused(response: Any) -> int:
    assert "error" in json.loads(response.content)
    return response.status_code


async def _held_for(seconds: float) -> None:
    """The dead run's hold on the thread ends in ``seconds``."""
    lease = timezone.now() + timedelta(seconds=seconds)
    await StoredThreadRun.objects.aupdate(lease_expires_at=lease)


@_each_way
@_each_shape
async def test_it_runs_its_call_once(ahead: Any, way: str) -> None:
    thread = await _killed(*ahead, _PURGE)

    ended = [await _send(thread, run_id, way) for run_id in ("second", "third")]

    assert (ended, thread.ran) == (["RUN_FINISHED", 404], ["old"])


@_each_way
@_each_answer
async def test_of_two_answers_that_both_read_the_call_as_held_one_is_taken(
    answer: Any, way: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = await _killed(_LOOK, _PURGE)
    ended: list[Any] = []

    async def overtake(*_args: Any) -> None:
        ended.append(await _send(thread, "inner", way, answer))

    _interleaved(monkeypatch, "outer", overtake)
    ended.append(await _send(thread, "outer", way))

    assert ended == ["RUN_FINISHED", 404]
    assert thread.ran == (["old"] if answer is _APPROVED else [])


@_each_way
async def test_of_two_answers_the_one_sent_while_the_other_runs_is_refused(way: str) -> None:
    thread = await _killed(_PURGE)
    messages, source = ([], "first") if way == "resumed" else (_POSTED, None)
    first = await thread.answered("second", *messages, answers=[_APPROVED], source=source)

    assert await _send(thread, "third", way) == 409

    assert _frames(await _drain(first))[-1]["type"] == "RUN_FINISHED"
    assert thread.ran == ["old"]


@_each_way
@_each_shape
async def test_it_runs_nothing_after_a_denial(ahead: Any, way: str) -> None:
    thread = await _killed(*ahead, _PURGE)
    assert await _send(thread, "second", way, _DENIED) == "RUN_FINISHED"

    assert await _send(thread, "third", way) == 404

    assert thread.ran == []


@_each_way
async def test_it_runs_nothing_on_another_thread(way: str) -> None:
    thread = await _killed(_PURGE)

    assert await _send(thread, "second", way, thread_id="t2") == 404

    assert thread.ran == []


@_each_way
@_each_shape
async def test_it_waits_until_the_dead_run_no_longer_holds_the_thread(ahead: Any, way: str) -> None:
    thread = await _killed(*ahead, _PURGE)
    await _held_for(30)
    assert await _send(thread, "second", way) == 409
    assert thread.ran == []

    await _held_for(-1)

    assert await _send(thread, "third", way) == "RUN_FINISHED"
    assert thread.ran == ["old"]


@_each_shape
async def test_so_does_the_answer_to_a_question(ahead: Any) -> None:
    thread = await _killed(*ahead, _QUESTION)
    await _held_for(30)
    asked = len(thread.seen)

    response = await thread.answered("second", _ANSWER, source="first")

    assert (response.status_code, json.loads(response.content)["run_id"]) == (409, "first")
    assert len(thread.seen) == asked


async def test_a_prompt_for_a_live_run_that_stored_nothing_is_still_not_found() -> None:
    thread = await _killed(_PURGE)
    await _held_for(30)

    response = await thread.answered("second", _user("u2", "hello"), source="unknown")

    assert response.status_code == 404


@pytest.mark.parametrize(
    "change",
    [{"status": ThreadRunStatus.IDLE, "waiting": None}, None],
    ids=["cleared", "deleted"],
)
@_each_way
async def test_it_runs_nothing_once_a_recorded_park_is_gone(way: str, change: Any) -> None:
    thread = _Asks(await _user_named("asked"), _PURGE)
    await thread.post("first", _user("u1", "purge it"))
    rows = StoredThreadRun.objects.filter(status=ThreadRunStatus.WAITING)
    assert await (rows.aupdate(**change) if change else rows.adelete())

    assert await _send(thread, "second", way) == 404

    assert thread.ran == []


@_each_way
async def test_it_runs_nothing_once_a_recorded_park_was_taken_by_a_run_that_was_killed(
    way: str,
) -> None:
    thread = _Asks(await _user_named("asked"), _PURGE)
    await thread.post("first", _user("u1", "purge it"))
    await thread.killed("second", answers=[_DENIED], source="first")

    assert await _send(thread, "third", way) == 404

    assert thread.ran == []


@_each_way
async def test_it_runs_nothing_where_the_thread_was_deleted_while_the_dead_run_held_it(
    way: str,
) -> None:
    thread = await _killed(_PURGE)
    await _held_for(30)
    request = type("Request", (), {"user": thread.user})()
    await thread.worker.conversations.delete("t1", request=request)
    assert await DefaultStepStore(request).latest_snapshot(run_id="first", include_interrupted=True)
    await _held_for(-1)

    assert await _send(thread, "second", way) == 404

    assert thread.ran == []


async def _given_back() -> _Asks:
    """A thread without its row, whose question was answered by a run that failed to start."""
    starts, queue = _Starts(), DefaultInboundQueue()
    options = {"capabilities": [starts], "inbound_queue": queue, "agent_id": "helper"}
    thread = await _killed(_QUESTION, **options)
    starts.fails = True
    failed = await thread.post("second", _ANSWER, source="first")
    starts.fails = False
    await delete_only_the_conversation()
    assert (failed[-1]["type"], len(thread.seen)) == ("RUN_ERROR", 1)
    return thread


async def test_a_question_given_back_on_a_deleted_thread_is_not_answered() -> None:
    thread = await _given_back()

    response = await thread.answered("third", _ANSWER, source="first")

    assert len(thread.seen) == 1
    body = {"error": "that thread cannot be run", "thread_id": "t1"}
    assert (response.status_code, json.loads(response.content)) == (409, body)


async def test_an_answer_to_another_call_of_that_thread_is_not_found() -> None:
    thread = await _given_back()

    response = await thread.answered("third", {**_ANSWER, "toolCallId": "c-else"}, source="first")

    assert (_refused(response), len(thread.seen)) == (404, 1)


async def test_a_mount_without_a_conversation_store_takes_it() -> None:
    thread = await _killed(_PURGE, conversation_store=None)

    assert await _send(thread, "second", "resumed") == "RUN_FINISHED"

    assert thread.ran == ["old"]


class _Claimless(DefaultStepStore):
    """A step store of a project's own, which cannot hand an approval to one run."""

    claim_approval = release_approval = settle_approval = None


@_each_way
async def test_a_step_store_that_hands_out_no_approvals_runs_nothing(way: str) -> None:
    thread = await _killed(_PURGE, step_store=_Claimless)

    assert await _send(thread, "second", way) == 404

    assert thread.ran == []


async def test_a_step_store_that_hands_out_no_approvals_still_takes_the_answer_to_a_question() -> (
    None
):
    thread = await _killed(_QUESTION, step_store=_Claimless)

    await thread.post("second", _ANSWER, source="first")

    assert _read(thread.seen[-1]) == [("call", "c-ask"), ("c-ask", "blue")]


async def test_a_run_that_answered_one_and_was_killed_as_it_asked_again_is_answered_too() -> None:
    thread = await _killed(_QUESTION, _PURGE)
    await thread.killed("second", _ANSWER, source="first")

    frames = await thread.post("third", answers=[_APPROVED], source="second")

    assert (frames[-1]["type"], thread.ran) == ("RUN_FINISHED", ["old"])
    assert _read(thread.seen[-1])[1:] == [
        ("c-ask", "blue"),
        ("call", "c-purge"),
        ("c-purge", "purged old"),
    ]


async def _dies(run_id: str) -> None:
    """The thread as ``run_id`` leaves it when its worker is killed before it records the park."""
    lapsed = timezone.now() - timedelta(seconds=1)
    fields = {"status": "running", "waiting": None, "active_run_id": run_id}
    await StoredThreadRun.objects.aupdate(**fields, lease_expires_at=lapsed)


async def test_a_worker_runs_a_queued_one_once() -> None:
    calls = _Calls("delete_thing", _DELETE_ARGS)
    server, queue, stop = await _parked_on_queue(calls)
    await _dies(stop.run_id)

    assert (await _resume_on(server, stop, "r-queued")).status_code == 200
    await queue.work()

    assert calls.ran == ["widget-1"]
    assert (await _resume_on(server, stop, "r-late")).status_code == 404


async def test_a_worker_does_not_run_a_queued_one_whose_thread_was_deleted_meanwhile() -> None:
    calls = _Calls("delete_thing", _DELETE_ARGS)
    server, queue, stop = await _parked_on_queue(calls)
    await _dies(stop.run_id)

    assert (await _resume_on(server, stop, "r-queued")).status_code == 200
    request = type("Request", (), {"user": authenticated_user()})()
    await DefaultConversationStore().delete(stop.thread_id, request=request)
    [done] = await queue.work()

    assert done.service_result.outcome is RunOutcome.CANCELLED
    assert calls.ran == []


async def test_a_mount_without_a_step_store_takes_a_result_once_the_row_is_gone() -> None:
    thread = _Asks(
        await _user_named("asked"),
        step_store=None,
        inbound_queue=DefaultInboundQueue(),
        agent_id="helper",
    )
    await thread.post("first", _user("u0", "hello"))
    await delete_only_the_conversation()
    picked = [_user("u1", "pick"), _asks("c-pick", "pick", {}), _PICKED]

    frames = await thread.post("second", *picked)

    assert frames[-1]["type"] == "RUN_FINISHED"


@pytest.mark.parametrize(
    ("took", "source"),
    [(_ANSWER, "first"), (_user("u2", "never mind"), None)],
    ids=["an-answer", "a-new-message"],
)
@_each_shape
async def test_a_recorded_question_taken_by_a_run_that_failed_at_once_is_still_answered(
    ahead: Any, took: Any, source: str | None
) -> None:
    thread = _Asks(await _user_named("asked"), *ahead, _QUESTION)
    await thread.post("first", _user("u1", "purge it"))
    thread.script = ["FAIL"]
    assert (await thread.post("second", took, source=source))[-1]["type"] == "RUN_ERROR"

    frames = await thread.post("third", _ANSWER, source="first")

    assert frames[-1]["type"] == "RUN_FINISHED"
    assert _read(thread.seen[-1])[-1] == ("c-ask", "blue")


@_each_way
async def test_it_runs_after_a_denial_whose_run_failed_at_once(way: str) -> None:
    thread = _Asks(await _user_named("asked"), _PURGE)
    await thread.post("first", _user("u1", "purge it"))
    thread.script = ["FAIL"]
    assert await _send(thread, "second", way, _DENIED) == "RUN_ERROR"

    assert await _send(thread, "third", way) == "RUN_FINISHED"

    assert thread.ran == ["old"]
