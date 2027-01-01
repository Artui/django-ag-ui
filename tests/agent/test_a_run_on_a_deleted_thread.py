from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models import (
    StoredConversation,
    StoredRunLog,
    StoredThreadRun,
)
from django_spec_agents.persistence.anonymous_operation_error import AnonymousOperationError
from django_spec_agents.persistence.types.conversation import Conversation

from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from tests.agent.test_a_run_that_met_the_round_limit import _RESULT, _STORES, _Chat
from tests.agent.test_agui_view import _cancel_mid_stream, _drain
from tests.agent.test_resumed_history_through_the_view import _frames, _user
from tests.agent.worker_queue import WorkerQueue
from tests.authed_request_factory import AuthedAsyncRequestFactory, authenticated_user
from tests.plain_store import PlainStore
from tests.stored_messages import load_messages, save_messages

pytestmark = pytest.mark.django_db(transaction=True)

_RUNS: dict[str, Any] = {"step_store": DefaultStepStore, "run_store": DefaultRunStore()}


class _MidRun(_Chat):
    """A chat that awaits ``meanwhile`` once, while the model answers."""

    meanwhile: Callable[[], Awaitable[Any]] | None = None

    async def _stream(self, messages: Any, info: Any) -> Any:
        act, self.meanwhile = self.meanwhile, None
        if act is not None:
            yield "so far"
            await act()
        async for part in super()._stream(messages, info):
            yield part


async def _delete(thread_id: str = "t1") -> None:
    request = AuthedAsyncRequestFactory().delete("/")
    await DefaultConversationStore().delete(thread_id, request=request)


async def _threads() -> list[str]:
    return [row.thread_id async for row in StoredConversation.objects.order_by("thread_id")]


async def _status() -> str:
    return (await StoredThreadRun.objects.aget(thread_id="t1")).status


async def _ended() -> None:
    for _ in range(300):
        if await _status() != "running":
            return
        await asyncio.sleep(0.01)
    raise AssertionError("the run never ended")


@pytest.mark.parametrize("fails", [False, True], ids=["answered", "failed"])
@_STORES
async def test_a_thread_deleted_during_a_run_stays_deleted(stores: Any, fails: bool) -> None:
    chat = _MidRun(**stores)
    await chat.run("r1", [_user("u1", "hello")])
    assert await _threads() == ["t1"]

    chat.meanwhile, chat.fails = _delete, fails
    await chat.run("r2", [_user("u2", "and then")])

    assert await _threads() == []


async def test_a_new_thread_deleted_after_its_run_saved_the_start_stays_deleted() -> None:
    chat = _MidRun(step_store=DefaultStepStore)
    held: list[list[str]] = []

    async def deletes() -> None:
        held.append(await _threads())
        await _delete()

    chat.meanwhile = deletes
    await chat.run("r1", [_user("u1", "hello")])

    assert (held, await _threads()) == ([["t1"]], [])


@_STORES
async def test_a_new_thread_is_stored_by_its_first_run(stores: Any) -> None:
    chat = _MidRun(**stores)
    await chat.run("r1", [_user("u1", "hello")])

    assert [m["content"] for m in await load_messages("t1")] == ["hello", "done"]


@_STORES
async def test_a_run_the_client_left_makes_no_deleted_thread_anew(stores: Any) -> None:
    chat = _MidRun(**stores)
    await chat.run("r1", [_user("u1", "hello")])

    async def deletes() -> None:
        await _delete()
        await asyncio.Event().wait()

    chat.meanwhile = deletes
    await _cancel_mid_stream(await chat.post("r2", [_user("u2", "and then")]), "so far")

    assert await _threads() == []


async def test_a_resume_of_a_thread_deleted_during_it_leaves_it_deleted() -> None:
    chat = _MidRun(**_RUNS)
    await chat.met_the_limit()

    chat.meanwhile = _delete
    await chat.run("r2", [_RESULT], source="r1")

    assert await _threads() == []


async def test_a_detached_run_leaves_its_deleted_thread_deleted() -> None:
    chat = _MidRun(**_RUNS)
    await chat.run("r1", [_user("u1", "hello")])

    chat.meanwhile = _delete
    await chat.run("r2", [_user("u2", "and then")], detach=True)
    await _ended()

    assert await _threads() == []
    assert [log.run_id async for log in StoredRunLog.objects.all()] == ["r2"]


async def test_a_worker_leaves_a_thread_deleted_during_its_run_deleted() -> None:
    chat = _MidRun(id="helper", **_RUNS)
    queue = WorkerQueue(AGUIHeadlessRunner(chat.server))
    runner = AGUIHeadlessRunner(chat.server, queue=queue)
    for meanwhile, left in ((None, ["t1"]), (_delete, [])):
        chat.meanwhile = meanwhile
        await runner.start("helper", "hello", authenticated_user(), timeout=5, thread_id="t1")
        await queue.work()
        assert await _threads() == left


async def test_a_thread_deleted_before_a_worker_takes_its_run_up_is_made_anew() -> None:
    chat = _MidRun(id="helper", **_RUNS)
    await chat.run("r1", [_user("u1", "hello")])
    queue = WorkerQueue(AGUIHeadlessRunner(chat.server))
    runner = AGUIHeadlessRunner(chat.server, queue=queue)
    await runner.start("helper", "and then", authenticated_user(), timeout=5, thread_id="t1")
    await _delete()
    await queue.work()

    assert [m["content"] for m in await load_messages("t1")] == ["and then", "done"]


async def _fork(chat: _Chat) -> None:
    """Resume r1 into the thread t2, which is the fork of t1."""
    body = {
        "threadId": "t2",
        "runId": "r2",
        "state": {},
        "messages": [_user("u2", "another way")],
        "tools": [],
        "context": [],
        "forwardedProps": {},
    }
    request = AuthedAsyncRequestFactory().post(
        "/", data=json.dumps(body), content_type="application/json"
    )
    response = await chat._route("resume")(request, resume_from="r1")
    assert _frames(await _drain(response))[-1]["type"] == "RUN_FINISHED"


@pytest.mark.parametrize("deleted", ["", "t1", "t2"], ids=["none", "source", "fork"])
async def test_a_fork_makes_its_own_thread_and_no_deleted_one(deleted: str) -> None:
    chat = _MidRun(**_RUNS)
    await chat.run("r1", [_user("u1", "hello")])
    chat.meanwhile = lambda: _delete(deleted)
    await _fork(chat)

    assert await _threads() == [name for name in ("t1", "t2") if name != deleted]


async def test_a_run_keeps_its_save_where_something_else_changed_the_thread() -> None:
    chat = _MidRun()
    await chat.run("r1", [_user("u1", "hello")])

    async def changes() -> None:
        request = AuthedAsyncRequestFactory().get("/")
        await DefaultConversationStore().rename("t1", "Renamed", request=request)
        await save_messages("t1", [{"id": "h1", "role": "user", "content": "the host's"}])

    chat.meanwhile = changes
    await chat.run("r2", [_user("u1", "hello"), _user("u2", "and then")])

    assert [m["content"] for m in await load_messages("t1")][-1] == "so fardone"
    assert (await StoredConversation.objects.aget()).title == "Renamed"


async def _approved(chat: _Chat, call: str) -> int:
    """The status of an approval of ``call``, sent to r2, the run that asked for it."""
    answer = {"interruptId": f"int-{call}", "status": "resolved", "payload": {"approved": True}}
    body = {"threadId": "t1", "runId": "r3", "state": {}, "messages": [], "resume": [answer]}
    request = AuthedAsyncRequestFactory().post(
        "/",
        data=json.dumps({**body, "tools": [], "context": [], "forwardedProps": {}}),
        content_type="application/json",
    )
    response = await chat._route("resume")(request, resume_from="r2")
    if response.status_code == 200:
        await _drain(response)
    return response.status_code


@pytest.mark.parametrize("deleted", [True, False])
async def test_a_run_leaves_no_wait_on_a_deleted_thread(deleted: bool) -> None:
    chat = _MidRun(**_RUNS)
    await chat.run("r1", [_user("u1", "hello")])
    chat.picks = ("held",)
    if deleted:
        chat.meanwhile = _delete
    await chat.run("r2", [_user("u2", "purge it")])

    assert await _status() == ("idle" if deleted else "waiting")
    assert await _threads() == ([] if deleted else ["t1"])
    assert await _approved(chat, "held") == (404 if deleted else 200)
    assert await _threads() == ([] if deleted else ["t1"])


async def test_a_store_without_the_conditional_save_is_used_as_before() -> None:
    store = PlainStore()
    chat = _MidRun(conversation_store=store)
    await chat.run("r1", [_user("u1", "hello")])
    store.calls.clear()
    chat.meanwhile = _delete
    await chat.run("r2", [_user("u2", "and then")])

    assert store.calls == ["load", "save"]
    assert await _threads() == ["t1"]


class _LooksBadly(DefaultConversationStore):
    """A store whose next ``exists`` raises ``error``."""

    error: Exception | None = None

    async def exists(self, thread_id: str, *, request: Any) -> bool:
        error, self.error = self.error, None
        if error is not None:
            raise error
        return await super().exists(thread_id, request=request)


async def test_a_run_that_could_not_look_for_its_thread_still_saves_it(
    caplog: pytest.LogCaptureFixture,
) -> None:
    store = _LooksBadly()
    chat = _MidRun(conversation_store=store)
    for run_id in ("r1", "r2"):
        store.error = RuntimeError("the database went away")
        await chat.run(run_id, [_user("u1", "hello")])
        assert f"run {run_id} could not look for its thread" in caplog.text

    assert [m["content"] for m in await load_messages("t1")] == ["hello", "done"]


async def test_a_caller_the_store_refuses_runs_without_a_thread(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class Refuses(DefaultConversationStore):
        async def exists(self, thread_id: str, *, request: Any) -> bool:
            raise AnonymousOperationError("nobody")

        async def save(self, conversation: Conversation, *, request: Any) -> None:
            raise AssertionError("not reached")

    await _MidRun(conversation_store=Refuses()).run("r1", [_user("u1", "hello")])

    assert (await _threads(), caplog.text) == ([], "")
