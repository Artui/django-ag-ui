from __future__ import annotations

import json
from typing import Any

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest, JsonResponse
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.models import StoredConversation
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus

from django_ag_ui import FixedWindowThrottle
from django_ag_ui.agent.agui_server import AGUIServer
from tests.agent.saved_by_an_older_release import saved_by_an_older_release
from tests.agent.test_compaction_strategies import _long_thread, _sliding
from tests.agent.test_park_run import _DELETE_ARGS, _Calls, _guarded, _parked
from tests.agent.test_queued_browser_start import (
    _drain,
    _Model,
    _parked_on_queue,
    _post,
    _resume_on,
    _route,
    _server,
    _state,
    _turn,
)
from tests.agent.test_resumed_history_through_the_view import _user

pytestmark = pytest.mark.django_db(transaction=True)


class _Gate:
    """A ``before_run`` that records what it is asked, and refuses with 402 while ``shut``."""

    def __init__(self, *, shut: bool = False) -> None:
        self.shut = shut
        self.asked: list[tuple[Any, str, str]] = []

    def __call__(self, request: HttpRequest, thread_id: str, run_id: str) -> Any:
        self.asked.append((request.user.pk, thread_id, run_id))
        return JsonResponse({"error": "over your plan"}, status=402) if self.shut else None


async def _start(server: AGUIServer, run_id: str, thread: str = "t1", **options: Any) -> Any:
    options.setdefault("detach", False)
    messages = options.pop("messages", [_user(f"u-{run_id}", f"ask {run_id}")])
    source = options.pop("fork", None)
    request = _post(_turn(run_id, thread, messages, **options))
    if source is None:
        return await _route(server, "endpoint")(request)
    return await _route(server, "fork")(request, resume_from=source)


def _over_plan(response: Any) -> bool:
    return response.status_code == 402 and json.loads(response.content) == {
        "error": "over your plan"
    }


async def test_a_refused_start_answers_with_the_hosts_response_and_claims_nothing() -> None:
    model, gate = _Model(), _Gate(shut=True)
    server = _server(model, before_run=gate)

    refused = await _start(server, "r1")

    assert _over_plan(refused)
    assert (model.prompts, await _state()) == ([], None)
    assert gate.asked == [(1, "t1", "r1")]
    gate.shut = False
    assert "RUN_FINISHED" in await _drain(await _start(server, "r1"))


@pytest.mark.parametrize("detach", [False, True], ids=["streamed", "queued"])
async def test_a_refused_resume_leaves_the_parked_call_to_be_answered(detach: bool) -> None:
    calls, gate = _Calls("delete_thing", _DELETE_ARGS), _Gate(shut=True)
    server, queue, stop = await _parked_on_queue(calls)
    server._view._before_run = gate
    before = await _state(stop.thread_id)

    refused = await _resume_on(server, stop, "r2", detach=detach)

    assert _over_plan(refused)
    assert await _state(stop.thread_id) == before
    assert (before.status, queue.enqueued) == (ThreadRunStatus.WAITING, [])
    gate.shut = False
    await _resume_on(server, stop, "r2", detach=detach)
    await queue.work()
    assert calls.ran == ["widget-1"]
    assert gate.asked == [(1, stop.thread_id, "r2")] * 2


@pytest.mark.parametrize("detach", [False, True], ids=["streamed", "detached"])
async def test_a_refused_fork_leaves_no_copy_of_the_thread(detach: bool) -> None:
    gate = _Gate()
    server = _server(_Model(), before_run=gate)
    await _drain(await _start(server, "r1"))
    gate.shut = True

    refused = await _start(server, "r2", "t2", fork="r1", detach=detach)

    assert _over_plan(refused)
    stored = await DefaultConversationStore().load("t2", request=_post(b"{}"))
    assert (stored, await _state("t2")) == (None, None)
    assert gate.asked[1:] == [(1, "t2", "r2")]
    gate.shut = False
    assert "RUN_FINISHED" in await _drain(await _start(server, "r2", "t2", fork="r1"))


async def test_a_queued_start_is_asked_about_once_and_enqueues_nothing_when_refused() -> None:
    calls, gate = _Calls("delete_thing", _DELETE_ARGS), _Gate(shut=True)
    server, queue, _ = await _parked_on_queue(calls)
    server._view._before_run = gate

    refused = await _start(server, "r1", detach=True)

    assert _over_plan(refused)
    assert (queue.enqueued, await _state()) == ([], None)
    gate.shut = False
    assert (await _start(server, "r1", detach=True)).status_code == 200
    await queue.work()
    assert gate.asked == [(1, "t1", "r1")] * 2


async def test_a_start_that_a_409_refuses_does_not_reach_the_hook() -> None:
    gate = _Gate()
    server = _server(_Model(), before_run=gate)
    await _drain(await _start(server, "r1"))
    held = await _start(server, "r2", "t2")
    gate.asked.clear()

    busy = await _start(server, "r3", "t2")
    reused = await _start(server, "r1", "t3")
    stored = await _start(server, "r4", "t1", fork="r1")

    assert [r.status_code for r in (busy, reused, stored)] == [409] * 3
    assert json.loads(busy.content) == {
        "error": "the thread has a run in progress",
        "thread_id": "t2",
        "run_id": "r2",
    }
    assert json.loads(reused.content) == {"error": "that run id was used before", "run_id": "r1"}
    assert gate.asked == []
    await _drain(held)


async def test_a_reused_run_id_with_only_a_step_store_does_not_reach_the_hook() -> None:
    calls, gate = _Calls("delete_thing", _DELETE_ARGS), _Gate()
    options = {**_guarded(calls), "run_store": None}
    server = AGUIServer(options.pop("registry"), id="helper", before_run=gate, **options)
    asked = await _start(server, "r1")
    assert "delete_thing" in await _drain(asked)
    gate.asked.clear()
    approval = {"interruptId": "int-call-1", "status": "resolved", "payload": {"approved": True}}

    def answer(run_id: str) -> Any:
        body = json.loads(_turn(run_id, "t1", [], detach=False))
        return _post(json.dumps({**body, "resume": [approval]}).encode())

    reused = await _route(server, "resume")(answer("r1"), resume_from="r1")

    assert (reused.status_code, gate.asked) == (409, [])
    await _drain(await _route(server, "resume")(answer("r2"), resume_from="r1"))
    assert (calls.ran, gate.asked) == (["widget-1"], [(1, "t1", "r2")])


async def test_an_edit_of_a_compacted_prompt_does_not_reach_the_hook() -> None:
    gate = _Gate()
    server = _server(_Model(), before_run=gate, capabilities=_sliding())
    await _drain(await _start(server, "r1", messages=_long_thread()))
    gate.asked.clear()
    await saved_by_an_older_release()
    edited = [_user("u5", "question 5, reworded")]

    refused = await _drain(await _start(server, "r2", "t2", fork="r1", messages=edited))

    assert "compacted out of the history" in refused
    assert gate.asked == []


async def test_a_hook_that_raises_leaves_the_thread_free() -> None:
    def broken(request: HttpRequest, thread_id: str, run_id: str) -> None:
        raise RuntimeError("the billing service is down")

    server = _server(_Model(), before_run=broken)

    with pytest.raises(RuntimeError, match="billing"):
        await _start(server, "r1")

    assert await _state() is None


async def test_the_hook_may_query_and_a_mount_with_no_run_store_calls_it() -> None:
    seen: list[bool] = []

    def gate(request: HttpRequest, thread_id: str, run_id: str) -> None:
        seen.append(StoredConversation.objects.filter(thread_id=thread_id).exists())

    server = _server(_Model(), before_run=gate, run_store=None)

    assert "RUN_FINISHED" in await _drain(await _start(server, "r1"))
    assert seen == [False]


async def test_the_throttle_is_spent_before_the_hook_refuses() -> None:
    spent: list[Any] = []

    class _Counts(FixedWindowThrottle):
        def consume(self, request: HttpRequest) -> int | None:
            spent.append(request.user.pk)
            return 30 if len(spent) > 1 else None

    gate = _Gate(shut=True)
    server = _server(_Model(), before_run=gate, throttle=_Counts(max_runs=9, per_seconds=60))

    codes = [(await _start(server, run_id)).status_code for run_id in ("r1", "r2")]

    assert (codes, spent, len(gate.asked)) == ([402, 429], [1, 1], 1)


async def test_a_headless_run_is_not_put_to_the_hook() -> None:
    gate = _Gate(shut=True)
    options = _guarded(_Calls("delete_thing", _DELETE_ARGS))
    server = AGUIServer(options.pop("registry"), id="helper", before_run=gate, **options)

    stop, _ = await _parked(server)

    assert (len(stop.waiting), gate.asked) == (1, [])


async def _async_gate(request: HttpRequest, thread_id: str, run_id: str) -> None:
    return None


class _AsyncGate:
    async def __call__(self, request: HttpRequest, thread_id: str, run_id: str) -> None:
        return None


@pytest.mark.parametrize("gate", [_async_gate, _AsyncGate()], ids=["function", "object"])
def test_an_async_before_run_hook_is_refused(gate: Any) -> None:
    with pytest.raises(ImproperlyConfigured, match="before_run must be synchronous"):
        _server(_Model(), before_run=gate)
