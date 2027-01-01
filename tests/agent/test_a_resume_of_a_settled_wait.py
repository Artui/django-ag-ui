from __future__ import annotations

import asyncio
import json
import logging
from datetime import timedelta
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.core.management import call_command
from django_spec_agents import RunNotParkedError
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models import StoredThreadRun
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus

from django_ag_ui.agent.agui_headless_runner import AGUIHeadlessRunner
from django_ag_ui.agent.thread_busy_error import ThreadBusyError
from django_ag_ui.agent.utils import claim_headless
from tests.agent.test_a_run_that_met_the_round_limit import (
    _READ,
    _RESULT,
    _STOPPED,
    _Chat,
    _read,
)
from tests.agent.test_agui_view import _drain
from tests.agent.test_resumed_history_through_the_view import _user
from tests.agent.worker_queue import WorkerQueue
from tests.authed_request_factory import AuthedAsyncRequestFactory, authenticated_user
from tests.stored_messages import load_row, save_messages

pytestmark = pytest.mark.django_db(transaction=True)

_SECOND = {**_RESULT, "id": "picked-2", "toolCallId": "c2", "content": "red"}


class _Forwarding:
    """A proxy with no method of its own, as a host that scopes or counts writes one."""

    def __init__(self, lacks: str = "") -> None:
        self._inner = DefaultRunStore()
        self._lacks = lacks
        self.resumed: list[str | None] = []

    def __getattr__(self, name: str) -> Any:
        if name == self._lacks:
            raise AttributeError(name)
        if name == "claim":
            return self._claim
        return getattr(self._inner, name)

    async def _claim(self, *args: Any, resumes: str | None = None, **kwargs: Any) -> Any:
        self.resumed.append(resumes)
        return await self._inner.claim(*args, resumes=resumes, **kwargs)


class _FailsOnce(DefaultRunStore):
    def __init__(self) -> None:
        super().__init__()
        self.failures = 1

    async def settle_waiting(self, *args: Any, **kwargs: Any) -> bool:
        if self.failures:
            self.failures -= 1
            raise RuntimeError("a secret of the database")
        return await super().settle_waiting(*args, **kwargs)


class _BothRead(DefaultRunStore):
    """Holds each claim that resumes a run until two have come."""

    def __init__(self) -> None:
        super().__init__()
        self.both = asyncio.Event()
        self.resumed: list[str | None] = []

    async def claim(self, *args: Any, resumes: str | None = None, **kwargs: Any) -> Any:
        if args[1] != "r1":
            self.resumed.append(resumes)
            if len(self.resumed) == 2:
                self.both.set()
            await asyncio.wait_for(self.both.wait(), 10)
        return await super().claim(*args, resumes=resumes, **kwargs)


async def _settled(runs: Any = None, **stores: Any) -> _Chat:
    """A chat whose detached run ``r1`` met the limit, and whose page stored the result."""
    runs = DefaultRunStore() if runs is None else runs
    chat = _Chat(step_store=DefaultStepStore, run_store=runs, **stores)
    await chat.met_the_limit(detach=True)
    assert await chat.stop(_RESULT) == (200, {"thread_id": "t1", "stopped": _STOPPED})
    return chat


async def _listed(chat: _Chat) -> tuple[str, Any]:
    response = await chat._route("threads")(AuthedAsyncRequestFactory().get("/"))
    (row,) = json.loads(response.content)["threads"]
    return row["status"], [one["toolCallId"] for one in row.get("interrupts", [])]


async def _resumed(chat: _Chat, run_id: str, *messages: Any, **options: Any) -> int:
    """Resume ``r1`` to its end: the status the post was answered."""
    body = {"threadId": "t1", "runId": run_id, "state": {}, "messages": [*messages], "tools": []}
    body = {**body, "context": [], "forwardedProps": {"detach": True}}
    request = AuthedAsyncRequestFactory().post(
        "/", data=json.dumps(body), content_type="application/json"
    )
    response = await chat._route("resume")(request, resume_from="r1", **options)
    if response.status_code == 200 and response.streaming:
        await _drain(response)
    return response.status_code


async def test_a_thread_whose_results_are_stored_is_listed_as_idle() -> None:
    chat = _Chat(step_store=DefaultStepStore, run_store=DefaultRunStore())
    await chat.met_the_limit(detach=True)
    assert await _listed(chat) == ("waiting", ["c1"])

    first = await chat.stop(_RESULT)

    assert await _listed(chat) == ("idle", [])
    _, thread = await chat.thread()
    assert (thread["stopped"], thread["messages"][-1]) == (_STOPPED, _RESULT)
    assert await chat.stop(_RESULT) == first == (200, {"thread_id": "t1", "stopped": _STOPPED})
    assert (await chat.thread())[1] == thread


async def test_a_call_without_a_result_is_still_waited_on() -> None:
    chat = _Chat(step_store=DefaultStepStore, run_store=DefaultRunStore())
    await chat.met_the_limit("c1", "c2", detach=True)
    await chat.stop()
    assert await _listed(chat) == ("waiting", ["c1", "c2"])

    await chat.stop(_RESULT)

    assert await _listed(chat) == ("waiting", ["c2"])
    assert await _resumed(chat, "r2", _user("u2", "go on")) == 400
    assert await _resumed(chat, "r2", _SECOND, _user("u2", "go on")) == 200
    results = [said for kind, said in _read(chat.seen[-1]) if kind == "result"]
    assert sorted(results) == ["blue", "red"]


async def test_a_post_without_results_asks_the_run_store_for_nothing() -> None:
    asked: list[Any] = []

    class _Asked(DefaultRunStore):
        async def settle_waiting(self, *args: Any, **kwargs: Any) -> bool:
            asked.append(args)
            return await super().settle_waiting(*args, **kwargs)

    chat = _Chat(step_store=DefaultStepStore, run_store=_Asked())
    await chat.met_the_limit(detach=True)

    await chat.stop()
    assert asked == []
    await chat.stop(_RESULT)
    assert asked == [("t1", "r1", ["c1"])]
    await chat.stop(_RESULT)
    assert len(asked) == 2


async def test_a_thread_the_run_store_does_not_know_has_nothing_to_settle(
    caplog: pytest.LogCaptureFixture,
) -> None:
    await _Chat().met_the_limit()
    chat = _Chat(run_store=DefaultRunStore())

    with caplog.at_level(logging.ERROR, logger="django_ag_ui"):
        assert (await chat.stop(_RESULT))[0] == 200

    assert caplog.records == []


async def test_results_that_are_refused_settle_nothing() -> None:
    chat = _Chat(step_store=DefaultStepStore, run_store=DefaultRunStore())
    await chat.met_the_limit("c1", "c2", detach=True)

    status, _ = await chat.stop(_RESULT, {**_SECOND, "toolCallId": "unknown"})

    assert (status, await _listed(chat)) == (400, ("waiting", ["c1", "c2"]))


async def test_a_run_store_that_cannot_settle_lists_the_thread_as_before(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.ERROR, logger="django_ag_ui"):
        chat = await _settled(_Forwarding(lacks="settle_waiting"))
    assert caplog.records == []

    assert await _listed(chat) == ("waiting", ["c1"])
    assert await _resumed(chat, "r2", _user("u2", "go on")) == 200
    assert await _resumed(chat, "r3", _RESULT, _user("u2", "go on")) == 404


async def test_a_proxied_run_store_settles() -> None:
    chat = await _settled(_Forwarding())

    assert await _listed(chat) == ("idle", [])
    assert await _resumed(chat, "r2", _user("u2", "go on")) == 200
    assert _read(chat.seen[-1]) == [*_READ, ("prompt", "go on")]


async def test_a_failure_to_settle_keeps_the_results_and_the_next_post_settles(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.ERROR, logger="django_ag_ui"):
        chat = await _settled(_FailsOnce())

    (record,) = caplog.records
    assert "RuntimeError" in record.getMessage()
    assert "secret" not in caplog.text
    _, thread = await chat.thread()
    assert (thread["stopped"], thread["messages"][-1]) == (_STOPPED, _RESULT)
    assert await _listed(chat) == ("waiting", ["c1"])

    assert (await chat.stop(_RESULT))[0] == 200
    assert await _listed(chat) == ("idle", [])


async def test_results_that_come_before_the_runs_end_is_recorded_settle_it() -> None:
    """A page is sent RUN_FINISHED first, and may answer at once."""
    finishing, posted = asyncio.Event(), asyncio.Event()

    class _LateEnd(DefaultRunStore):
        async def finish(self, *args: Any, **kwargs: Any) -> bool:
            finishing.set()
            await asyncio.wait_for(posted.wait(), 10)
            return await super().finish(*args, **kwargs)

        async def settle_waiting(self, *args: Any, **kwargs: Any) -> bool:
            settled = await super().settle_waiting(*args, **kwargs)
            posted.set()
            return settled

    chat = _Chat(step_store=DefaultStepStore, run_store=_LateEnd())
    run = asyncio.ensure_future(chat.met_the_limit(detach=True))
    await asyncio.wait_for(finishing.wait(), 10)

    assert (await chat.stop(_RESULT))[0] == 200

    await run
    assert await _listed(chat) == ("idle", [])


@pytest.mark.parametrize("posts", [[], [_RESULT]], ids=["prompt", "with-the-result"])
async def test_a_settled_run_is_resumed_once(posts: Any) -> None:
    chat = await _settled()

    assert await _resumed(chat, "r2", *posts, _user("u2", "go on")) == 200
    assert _read(chat.seen[-1]) == [*_READ, ("prompt", "go on")]
    _, after = await chat.thread()
    assert [m.get("content") for m in after["messages"][-3:]] == ["blue", "go on", "done"]

    assert await _resumed(chat, "r3", _RESULT, _user("u2", "go on")) == 404
    assert len(chat.seen) == 2


async def test_a_run_store_that_resumes_no_run_by_name_resumes_a_settled_one_once() -> None:
    runs = _Forwarding(lacks="release")
    chat = await _settled(runs)

    assert await _resumed(chat, "r2", _user("u2", "go on")) == 200
    assert _read(chat.seen[-1]) == [*_READ, ("prompt", "go on")]
    claims = len(runs.resumed)
    assert await _resumed(chat, "r3", _RESULT, _user("u2", "go on")) == 404
    assert len(runs.resumed) == claims


async def test_a_run_that_was_killed_with_its_call_open_is_still_answered() -> None:
    chat = _Chat(step_store=DefaultStepStore, run_store=DefaultRunStore())
    await chat.met_the_limit(detach=True)
    killed = {"status": ThreadRunStatus.FAILED, "reason": "interrupted", "waiting": None}
    await StoredThreadRun.objects.aupdate(**killed)

    assert await _resumed(chat, "r2", _RESULT, _user("u2", "go on")) == 200
    assert _read(chat.seen[-1]) == [*_READ, ("prompt", "go on")]


@pytest.mark.parametrize("queued", [False, True], ids=["run", "queued"])
async def test_of_two_resumes_at_once_one_runs(queued: bool) -> None:
    runs = _BothRead()
    queue: list[WorkerQueue] = []

    class _Late:
        def enqueue(self, *args: Any, **kwargs: Any) -> str:
            return queue[0].enqueue(*args, **kwargs)

    chat = _Chat(
        id="browser",
        step_store=DefaultStepStore,
        run_store=runs,
        **({"firing_queue": _Late()} if queued else {}),
    )
    queue.append(WorkerQueue(AGUIHeadlessRunner(chat.server)))
    chat.picks = ("c1",)
    response = await chat.post("r1", [_user("u1", "pick one")], detach=True)
    if not queued:
        await _drain(response)
    await queue[0].work()
    await chat.stop(_RESULT)

    said = _user("u2", "go on")
    answered = await asyncio.gather(_resumed(chat, "r2", said), _resumed(chat, "r3", said))
    await queue[0].work()

    assert runs.resumed == ["r1", "r1"]
    assert sorted(answered) in ([200, 404], [200, 409])
    assert len(chat.seen) == 2
    assert _read(chat.seen[-1]) == [*_READ, ("prompt", "go on")]


async def test_a_resume_that_read_the_settled_thread_loses_to_one_that_has_ended() -> None:
    class _EndsFirst(DefaultRunStore):
        async def claim(self, *args: Any, **kwargs: Any) -> Any:
            if args[1] == "r3":
                assert await _resumed(chat, "r2", _user("u2", "go on")) == 200
            return await super().claim(*args, **kwargs)

    chat = await _settled(_EndsFirst())

    assert await _resumed(chat, "r3", _user("u3", "go on")) == 404
    assert len(chat.seen) == 2


async def _claim(chat: _Chat, runs: Any, run_id: str) -> bool:
    """Claim the thread as a headless start that answers its call does."""
    request = chat.server.headless_request(authenticated_user())
    lease = timedelta(minutes=5)
    return await claim_headless(
        runs, "t1", run_id, request=request, lease=lease, answers=["c1"], admit=None
    )


async def test_a_headless_start_claims_a_settled_run_as_a_park() -> None:
    chat = await _settled()
    runs = DefaultRunStore()

    assert await _claim(chat, runs, "r2") is True

    with pytest.raises(ThreadBusyError) as refused:
        await _claim(chat, runs, "r3")
    assert refused.value.run_id == "r2"


async def test_of_two_headless_claims_at_once_one_is_taken() -> None:
    runs = _BothRead()
    chat = await _settled(runs)

    first, second = await asyncio.gather(
        _claim(chat, runs, "r2"), _claim(chat, runs, "r3"), return_exceptions=True
    )

    assert runs.resumed == ["r1", "r1"]
    won, lost = (first, second) if first is True else (second, first)
    assert won is True
    assert isinstance(lost, ThreadBusyError)


async def test_a_headless_claim_that_read_the_settled_thread_loses_to_a_run_that_ended() -> None:
    class _EndsFirst(DefaultRunStore):
        async def claim(self, *args: Any, **kwargs: Any) -> Any:
            if args[1] == "r3":
                assert await _resumed(chat, "r2", _user("u2", "go on")) == 200
            return await super().claim(*args, **kwargs)

    runs = _EndsFirst()
    chat = await _settled(runs)

    with pytest.raises(RunNotParkedError):
        await _claim(chat, runs, "r3")


async def test_a_headless_claim_that_read_a_parked_thread_loses_to_a_run_that_failed() -> None:
    class _FailsFirst(DefaultRunStore):
        async def claim(self, *args: Any, **kwargs: Any) -> Any:
            if args[1] == "r3":
                chat.fails = True
                assert await _resumed(chat, "r2", _RESULT, _user("u2", "go on")) == 200
            return await super().claim(*args, **kwargs)

    runs = _FailsFirst()
    chat = _Chat(step_store=DefaultStepStore, run_store=runs)
    await chat.met_the_limit(detach=True)

    with pytest.raises(RunNotParkedError):
        await _claim(chat, runs, "r3")


async def test_a_headless_claim_names_no_idle_run_to_a_store_that_cannot_settle() -> None:
    runs = _Forwarding(lacks="settle_waiting")
    chat = _Chat(step_store=DefaultStepStore, run_store=runs)
    await chat.met_the_limit()

    assert await _claim(chat, runs, "r2") is False
    assert runs.resumed == [None, None]


async def test_a_page_call_of_a_run_that_did_not_park_is_still_answered_without_a_page() -> None:
    chat = _Chat(id="browser", step_store=DefaultStepStore, run_store=DefaultRunStore())
    await chat.met_the_limit()

    stop = await AGUIHeadlessRunner(chat.server).run_to_first_stop(
        "browser", "", authenticated_user(), timeout=20, thread_id="t1", answers={"c1": "red"}
    )

    assert stop.outcome is RunOutcome.COMPLETED
    assert _read(chat.seen[-1]) == [*_READ[:-1], ("result", "red")]


async def test_a_settled_run_whose_steps_were_pruned_is_not_resumed() -> None:
    chat = await _settled()
    await sync_to_async(call_command)("agent_store_prune_runs", older_than="0h")

    assert await _resumed(chat, "r2", _RESULT, _user("u2", "go on")) == 404
    assert len(chat.seen) == 1
    assert await _claim(chat, DefaultRunStore(), "r3") is False


async def test_a_resume_that_fails_to_start_can_be_sent_again() -> None:
    class _Refuses:
        def enqueue(self, *args: Any, **kwargs: Any) -> str:
            raise RuntimeError("the queue is down")

    await _settled()
    chat = _Chat(
        id="browser",
        step_store=DefaultStepStore,
        run_store=DefaultRunStore(),
        firing_queue=_Refuses(),
    )
    with pytest.raises(RuntimeError, match="the queue is down"):
        await _resumed(chat, "r2", _user("u2", "go on"))

    chat = _Chat(step_store=DefaultStepStore, run_store=DefaultRunStore())
    assert (await chat.thread())[1]["stopped"] == _STOPPED
    assert await _resumed(chat, "r3", _user("u2", "go on")) == 200
    assert _read(chat.seen[-1]) == [*_READ, ("prompt", "go on")]


async def test_a_settled_run_whose_result_the_host_deleted_is_not_read_with_an_open_call() -> None:
    chat = await _settled()
    row = await load_row("t1")
    await save_messages("t1", [m for m in row if m.get("id") != _RESULT["id"]])

    assert await _resumed(chat, "r2", _user("u2", "go on")) == 200
    assert _read(chat.seen[-1]) == [("prompt", "pick one"), ("prompt", "go on")]


async def test_a_plain_start_on_a_settled_thread_runs() -> None:
    chat = await _settled()
    _, thread = await chat.thread()

    await chat.run("r2", [*thread["messages"], _user("u2", "go on")])

    assert _read(chat.seen[-1]) == [*_READ, ("prompt", "go on")]
    state = await DefaultRunStore().get("t1", request=AuthedAsyncRequestFactory().get("/"))
    assert state is not None
    assert (state.status, state.last_run_id) == (ThreadRunStatus.IDLE, "r2")
