from __future__ import annotations

import asyncio
import logging
from typing import Any

import pytest
from asgiref.sync import async_to_sync, sync_to_async
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest
from django_spec_agents.child_sessions.types.inbound_kind import InboundKind
from django_spec_agents.contrib.store.default_child_session_index import DefaultChildSessionIndex
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus
from django_spec_agents.work_items.types.work_state import WorkState
from pydantic_ai.models.function import DeltaToolCall

from django_ag_ui import AGUIHeadlessRunner, HeadlessThrottledError, start_from_sync
from django_ag_ui.agent.thread_busy_error import ThreadBusyError
from tests.agent import test_a_page_run_wakes_its_thread as page
from tests.agent import test_a_worker_finishes_what_its_run_starts as jobs
from tests.agent.team_mount import TeamMount
from tests.agent.test_park_run import _DELETE_ARGS, _Calls
from tests.agent.test_queued_browser_start import _body, _parked_on_queue, _post, _route
from tests.agent.test_queued_start import _runner_and_queue, _server, _state
from tests.agentapp.models import TeamWork
from tests.authed_request_factory import authenticated_user
from tests.routineapp.models import TeamRoutine
from tests.routineapp.people import person, routine
from tests.routines.test_firing_as_a_named_agent import _fire

pytestmark = pytest.mark.django_db(transaction=True)


class _Quota:
    """A ``Throttle`` that admits ``left`` more runs, recording whom it was asked about."""

    def __init__(self, left: int = 0) -> None:
        self.left = left
        self.asked: list[Any] = []

    def consume(self, request: HttpRequest) -> int | None:
        self.asked.append(request.user.pk)
        self.left -= 1
        return None if self.left >= 0 else 30


async def _start(runner: AGUIHeadlessRunner, thread_id: str = "t1", **options: Any) -> Any:
    user = authenticated_user()
    return await runner.start("helper", "go", user, timeout=5, thread_id=thread_id, **options)


async def _until(done: Any) -> None:
    for _ in range(300):
        if await done():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("it never came")


async def test_a_refused_start_raises_the_typed_error_and_claims_nothing() -> None:
    quota = _Quota()
    server = _server(headless_throttle=quota)

    with pytest.raises(HeadlessThrottledError, match="Try again in 30 seconds") as refused:
        await _start(AGUIHeadlessRunner(server))

    assert (refused.value.retry_after, quota.asked) == (30, [1])
    assert await _state(server, "t1") is None
    request = server.headless_request(authenticated_user())
    assert await DefaultConversationStore().load("t1", request=request) is None


async def test_a_queued_start_is_counted_once_and_not_again_by_its_worker() -> None:
    quota = _Quota(left=1)
    server, runner, queue = _runner_and_queue(_server(headless_throttle=quota))

    await _start(runner)
    await queue.work()
    with pytest.raises(HeadlessThrottledError):
        await _start(runner, "t2")

    assert (await _state(server, "t1")).status is ThreadRunStatus.IDLE
    assert (quota.asked, len(queue.enqueued)) == ([1, 1], 1)
    assert await _state(server, "t2") is None


async def test_a_start_on_a_busy_thread_is_refused_as_busy_and_not_counted() -> None:
    quota = _Quota(left=1)
    _, runner, _ = _runner_and_queue(_server(headless_throttle=quota))
    await _start(runner)

    with pytest.raises(ThreadBusyError):
        await _start(runner)

    assert quota.asked == [1]


async def test_a_browsers_run_is_not_counted_streamed_or_on_the_worker() -> None:
    quota = _Quota()
    server, queue, _ = await _parked_on_queue(_Calls("delete_thing", _DELETE_ARGS))
    server._view._headless_throttle = quota

    response = await _route(server, "endpoint")(_post(_body("r1")))
    [result] = await queue.work()

    assert response.status_code == 200
    assert (result.service_result.outcome, quota.asked) == (RunOutcome.WAITING, [])


@pytest.mark.parametrize("queued", [False, True], ids=["in-process", "queued"])
def test_a_start_from_sync_code_raises_the_typed_error(queued: bool) -> None:
    server, runner, queue = _runner_and_queue(_server(headless_throttle=_Quota()))
    user = authenticated_user()

    with pytest.raises(HeadlessThrottledError):
        start_from_sync(
            runner if queued else AGUIHeadlessRunner(server), "helper", "go", user, timeout=5
        )

    assert queue.enqueued == []


def test_a_child_session_tool_tells_the_model_and_its_run_goes_on() -> None:
    async def delegates(turn: int) -> Any:
        if turn > 1:
            return "I will try again later"
        args = '{"agent": "helper", "prompt": "look it up"}'
        return {0: DeltaToolCall(name="start_session", json_args=args, tool_call_id="c1")}

    team = jobs._Team(planner=delegates, helper=jobs._at_once)
    team.servers[1]._view._headless_throttle = _Quota()

    outcome = team.work("planner")

    stored = async_to_sync(team.store.load)("t-planner", request=team.request)
    assert stored is not None
    [told] = [m["content"] for m in stored.messages if m["role"] == "tool"]
    assert told == "The run was not started: too many were. Try again in 30 seconds."
    assert (outcome, team.turns) == (RunOutcome.COMPLETED, {"planner": 2, "helper": 0})
    index = DefaultChildSessionIndex(team.runs)
    parent = ThreadRef("t-planner", "planner")
    assert async_to_sync(index.children)(parent, request=team.request) == []


async def test_a_refused_wake_is_logged_and_its_message_waits_for_the_next_one(
    caplog: pytest.LogCaptureFixture,
) -> None:
    team = jobs._Team(planner=jobs._at_once)
    await team.keep("planner")
    quota = team.servers[0]._view._headless_throttle = _Quota()

    await team.tell("planner")

    [logged] = caplog.records
    assert "Could not wake" in logged.getMessage()
    assert logged.exc_info is not None and logged.exc_info[0] is HeadlessThrottledError
    assert (await team.unread("planner"), quota.asked) == (1, [1])
    assert await team.runs.get("t-planner", request=team.request) is None
    quota.left = 1
    await team.queue.wake(ThreadRef("t-planner", "planner"), request=team.request)

    async def read() -> bool:
        return bool(team.runs.ended)

    await _until(read)
    assert (await team.unread("planner"), team.turns) == (0, {"planner": 1})


async def test_a_refused_wake_after_a_run_is_logged_and_the_next_run_reads_the_message(
    caplog: pytest.LogCaptureFixture,
) -> None:
    mount = page._Mount()
    mount.server._view._headless_throttle = quota = _Quota()

    await mount.turn()

    async def refused() -> bool:
        return any("acting on a run's end" in r.getMessage() for r in caplog.records)

    await _until(refused)
    assert (await mount.pending(), await mount.status()) == (1, ThreadRunStatus.IDLE)
    assert (len(mount.sent), quota.asked) == (1, [1])
    await mount.turn(page._post("r-next"))
    assert await mount.pending() == 0
    assert "42 rows" in mount.sent[1]


async def test_a_refused_answer_leaves_the_question_parked_for_the_next_wake(
    caplog: pytest.LogCaptureFixture,
) -> None:
    mount = page._Mount(late=False)
    mount.asks = True
    await mount.turn()
    mount.server._view._headless_throttle = quota = _Quota()

    request = page._post()
    await mount.queue.enqueue(
        page._THREAD, InboundKind.ANSWER, {"text": "in blue"}, request=request
    )

    [kept] = await mount.inbox.pending(page._THREAD, request=request)
    assert (kept.taken_by, await mount.status()) == (None, ThreadRunStatus.WAITING)
    assert [r.levelno for r in caplog.records] == [logging.ERROR]
    quota.left = 1
    await mount.queue.wake(page._THREAD, request=request)

    async def idle() -> bool:
        return await mount.status() is ThreadRunStatus.IDLE

    await _until(idle)
    assert "in blue" in mount.sent[1]
    assert (await mount.pending(), quota.asked) == (0, [1, 1])


async def test_a_refused_firing_fails_and_its_routine_stays_on() -> None:
    quota = _Quota()
    mount = TeamMount(work_items=None, routine_model=TeamRoutine, headless_throttle=quota)
    ann = await sync_to_async(person)("ann")
    row = await sync_to_async(routine)(ann)

    with pytest.raises(HeadlessThrottledError):
        await _fire(mount, row, ann)

    await row.arefresh_from_db()
    assert (row.enabled, row.paused_reason, mount.ran) == (True, "", [])
    quota.left = 1
    assert (await _fire(mount, row, ann)).outcome == RunOutcome.COMPLETED
    assert quota.asked == [ann.pk] * 2


def test_refused_work_ends_failed_by_the_errors_name_and_its_parent_hears_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    team, item = jobs._work_for_a_planner(monkeypatch, jobs._at_once)
    team.servers[1]._view._headless_throttle = _Quota()

    with pytest.raises(HeadlessThrottledError):
        jobs._deliver(team, item)

    ended = TeamWork.objects.get()
    assert ended.state == WorkState.FAILED
    assert "HeadlessThrottledError" in ended.reason
    assert "None of it was done." in ended.reason
    assert team.turns == {"planner": 1, "helper": 0}
    assert async_to_sync(team.unread)("planner") == 0
    thread = async_to_sync(team.store.load)("t-planner", request=team.request)
    [reports] = [
        message["content"]["messages"]
        for message in thread.messages
        if message.get("activityType") == "pydantic_ai_enqueued_messages"
    ]
    [task] = [report["metadata"]["task"] for report in reports]
    assert (task["outcome"], task["body"]) == ("failed", ended.reason)


def test_an_async_headless_throttle_is_refused() -> None:
    class _Async:
        async def consume(self, request: HttpRequest) -> int | None:
            return None

    with pytest.raises(ImproperlyConfigured, match="_Async.consume is declared 'async def'"):
        _server(headless_throttle=_Async())
