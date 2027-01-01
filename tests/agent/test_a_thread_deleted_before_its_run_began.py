from __future__ import annotations

import dataclasses
import json
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_inbound_queue import DefaultInboundQueue
from django_spec_agents.contrib.store.models import (
    StoredConversation,
    StoredRunLog,
)
from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.persistence.types.thread_ref import ThreadRef

from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from tests.agent.test_a_run_on_a_deleted_thread import _RUNS, _delete, _status, _threads
from tests.agent.test_a_run_that_met_the_round_limit import _STORES, _Chat
from tests.agent.test_agui_view import _drain
from tests.agent.test_resumed_history_through_the_view import _user
from tests.agent.worker_queue import WorkerQueue
from tests.authed_request_factory import AuthedAsyncRequestFactory, authenticated_user
from tests.plain_store import PlainStore
from tests.queued_by_an_older_release import queued_by_an_older_release
from tests.stored_messages import load_messages, without_saved_run

pytestmark = pytest.mark.django_db(transaction=True)

_PARENT = ThreadRef("p1", "helper")
_LINEAGE = ChildLineageRecord(_PARENT, 1, None)


class _Deletes(DefaultConversationStore):
    """A store where the thread is deleted right after the ``due``-th read of that name."""

    def __init__(self) -> None:
        super().__init__()
        self.due: dict[str, int] = {}

    async def _count(self, name: str) -> None:
        self.due[name] = self.due.get(name, 0) - 1
        if self.due[name] == 0:
            await _delete()

    async def load(self, thread_id: str, *, request: Any) -> Conversation | None:
        found = await super().load(thread_id, request=request)
        await self._count("load")
        return found

    async def exists(self, thread_id: str, *, request: Any) -> bool:
        found = await super().exists(thread_id, request=request)
        await self._count("exists")
        return found


class _Late:
    """The queue of a mount that is built before the runner its queue needs."""

    queue: WorkerQueue

    def enqueue(self, *args: Any, **options: Any) -> str:
        return self.queue.enqueue(*args, **options)


def _on_queue(**stores: Any) -> tuple[_Chat, WorkerQueue]:
    late = _Late()
    chat = _Chat(id="helper", firing_queue=late, **{**_RUNS, **stores})
    late.queue = WorkerQueue(AGUIHeadlessRunner(chat.server))
    return chat, late.queue


async def _enqueue(chat: _Chat, queue: WorkerQueue, start: str, **links: Any) -> None:
    """Queue the run r2, or a headless one, that says "and then" on t1."""
    if start == "browser":
        await chat.post("r2", [_user("u2", "and then")], detach=True)
        return
    runner = AGUIHeadlessRunner(chat.server, queue=queue)
    await runner.start(
        "helper", "and then", authenticated_user(), timeout=5, thread_id="t1", **links
    )


_STARTS = pytest.mark.parametrize("start", ["browser", "headless"])


@_STORES
async def test_a_thread_deleted_after_the_view_read_it_stays_deleted(stores: Any) -> None:
    store = _Deletes()
    chat = _Chat(conversation_store=store, **stores)
    await chat.run("r1", [_user("u1", "hello")])
    store.due = {"load": 1}
    await chat.run("r2", [_user("u2", "and then")])

    assert (len(chat.seen), await _threads()) == (2, [])


@pytest.mark.parametrize("read", [1, 2, 3])
async def test_a_thread_deleted_while_its_resume_is_read_stays_deleted(read: int) -> None:
    store = _Deletes()
    chat = _Chat(conversation_store=store, **_RUNS)
    await chat.run("r1", [_user("u1", "hello")])
    body = {"threadId": "t1", "runId": "r2", "state": {}, "messages": [_user("u2", "and then")]}
    request = AuthedAsyncRequestFactory().post(
        "/",
        data=json.dumps({**body, "tools": [], "context": [], "forwardedProps": {}}),
        content_type="application/json",
    )
    store.due = {"load": read}
    response = await chat._route("resume")(request, resume_from="r1")
    if response.status_code == 200:
        await _drain(response)

    assert (store.due["load"] <= 0, await _threads()) == (True, [])


async def test_a_store_that_names_no_owner_is_asked_whose_thread_it_is() -> None:
    class Nameless(DefaultConversationStore):
        async def load(self, thread_id: str, *, request: Any) -> Conversation | None:
            found = await super().load(thread_id, request=request)
            return found and dataclasses.replace(found, owner_id=None)

    def deletes(*_: Any) -> None:
        StoredConversation.objects.all().delete()

    chat = _Chat(conversation_store=Nameless())
    await chat.run("r1", [_user("u1", "hello")])
    chat = _Chat(conversation_store=Nameless(), before_run=deletes)
    await chat.run("r2", [_user("u2", "and then")])

    assert await _threads() == []


@pytest.mark.parametrize("queued", [False, True])
async def test_a_thread_that_its_caller_may_only_read_is_stored_as_their_own(queued: bool) -> None:
    theirs = authenticated_user(2)

    class Opens(DefaultConversationStore):
        async def load(self, thread_id: str, *, request: Any) -> Conversation | None:
            owner = AuthedAsyncRequestFactory().get("/")
            owner.user = theirs
            own = await super().load(thread_id, request=request)
            return own or await super().load(thread_id, request=owner)

    request = AuthedAsyncRequestFactory().get("/")
    request.user = theirs
    row = Conversation("t1", [_user("u1", "hello")])
    await DefaultConversationStore().save(row, request=request)

    chat, queue = _on_queue(conversation_store=Opens())
    if queued:
        await _enqueue(chat, queue, "browser")
    else:
        await chat.run("r2", [_user("u2", "and then")])
    await queue.work()

    own = await DefaultConversationStore().load("t1", request=AuthedAsyncRequestFactory().get("/"))
    assert own is not None
    said = [m["content"] for m in without_saved_run(own.messages)]
    assert said[-2:] == ["and then", "done"]


@pytest.mark.parametrize("read", [1, 2])
async def test_a_thread_deleted_while_a_headless_run_reads_it_stays_deleted(read: int) -> None:
    store = _Deletes()
    chat = _Chat(id="helper", conversation_store=store, **_RUNS)
    await chat.run("r1", [_user("u1", "hello")])
    store.due = {"load": read}
    runner = AGUIHeadlessRunner(chat.server)
    await runner.run_to_first_stop(
        "helper", "and then", authenticated_user(), timeout=5, thread_id="t1"
    )

    assert (len(chat.seen), await _threads()) == (2, [])


@_STARTS
async def test_a_queued_run_whose_thread_is_deleted_meanwhile_asks_no_model(start: str) -> None:
    chat, queue = _on_queue()
    await chat.run("r1", [_user("u1", "hello")])
    await _enqueue(chat, queue, start)
    await _delete()
    [done] = await queue.work()

    assert done.service_result.outcome is RunOutcome.CANCELLED
    assert (len(chat.seen), await _threads(), await _status()) == (1, [], "idle")


@_STARTS
async def test_a_queued_run_makes_a_thread_that_was_not_there(start: str) -> None:
    chat, queue = _on_queue()
    await _enqueue(chat, queue, start)
    await queue.work()

    assert [m["content"] for m in await load_messages("t1")] == ["and then", "done"]


async def test_a_new_child_thread_deleted_while_its_run_is_queued_stays_deleted() -> None:
    chat, queue = _on_queue(inbound_queue=DefaultInboundQueue())
    await _enqueue(chat, queue, "headless", parent=_PARENT, lineage=_LINEAGE)
    assert await _threads() == ["t1"]
    await _delete()
    await queue.work()

    assert (chat.seen, await _threads()) == ([], [])


@_STARTS
async def test_a_run_queued_by_an_older_release_still_makes_its_thread_anew(start: str) -> None:
    chat, queue = _on_queue(inbound_queue=DefaultInboundQueue())
    await chat.run("r1", [_user("u1", "hello")])
    await _enqueue(chat, queue, start)
    await queued_by_an_older_release()
    await _delete()
    await queue.work()

    assert [m["content"] for m in await load_messages("t1")] == ["and then", "done"]


@_STARTS
async def test_a_queued_run_on_a_store_without_the_conditional_save_is_as_before(
    start: str,
) -> None:
    chat, queue = _on_queue(conversation_store=PlainStore())
    await chat.run("r1", [_user("u1", "hello")])
    await _enqueue(chat, queue, start)
    await _delete()
    await queue.work()

    assert [m["content"] for m in await load_messages("t1")] == ["and then", "done"]


@_STARTS
async def test_a_thread_deleted_as_a_worker_takes_its_run_up_stays_deleted(start: str) -> None:
    store = _Deletes()
    chat, queue = _on_queue(conversation_store=store)
    await chat.run("r1", [_user("u1", "hello")])
    await _enqueue(chat, queue, start)
    store.due = {"exists": 1}
    with pytest.raises(LookupError, match="'t1' was deleted"):
        await queue.work()

    assert (len(chat.seen), await _threads(), await _status()) == (1, [], "failed")


@_STARTS
async def test_a_thread_deleted_once_a_worker_read_it_stays_deleted(start: str) -> None:
    store = _Deletes()
    chat, queue = _on_queue(conversation_store=store)
    await chat.run("r1", [_user("u1", "hello")])
    await _enqueue(chat, queue, start)
    store.due = {"load": 1}
    await queue.work()

    assert (len(chat.seen), await _threads()) == (2, [])


@pytest.mark.parametrize("due", [{"exists": 1}, {"load": 1}], ids=["before", "during"])
async def test_a_worker_does_not_link_a_thread_that_was_deleted(due: dict[str, int]) -> None:
    store = _Deletes()
    chat, queue = _on_queue(conversation_store=store)
    await chat.run("r1", [_user("u1", "hello")])
    await _enqueue(chat, queue, "headless", routine_id="7")
    store.due = {**due}
    with pytest.raises(LookupError, match="'t1' was deleted"):
        await queue.work()

    assert (len(chat.seen), await _threads()) == (1, [])


async def test_a_queued_headless_run_can_be_resumed_from_its_log() -> None:
    chat, queue = _on_queue(inbound_queue=DefaultInboundQueue())
    await chat.run("r1", [_user("u1", "hello")])
    await _enqueue(chat, queue, "headless")
    await queue.work()
    queued = (await StoredRunLog.objects.exclude(run_id="r1").afirst()).run_id
    await chat.run("r3", [_user("u3", "once more")])
    await chat.run("r4", [_user("u4", "instead")], source=queued)

    assert [m["content"] for m in await load_messages("t1")][-2:] == ["instead", "done"]
