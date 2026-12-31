from __future__ import annotations

import asyncio
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.models import StoredConversation

from tests.agent.test_a_run_that_met_the_round_limit import _RESULT, _STORES, _Chat, _claimed
from tests.agent.test_resumed_history_through_the_view import _user
from tests.authed_request_factory import AuthedAsyncRequestFactory
from tests.stored_messages import load_messages, save_messages

pytestmark = pytest.mark.django_db(transaction=True)


def _once_the_stop_has_read(monkeypatch: pytest.MonkeyPatch, method: str, act: Any) -> None:
    """Run ``act`` right after the stop post first called ``method`` of the conversation store."""
    real = getattr(DefaultConversationStore, method)

    async def reads(self: Any, thread_id: str, *, request: Any) -> Any:
        found = await real(self, thread_id, request=request)
        if request.method == "PATCH":
            monkeypatch.setattr(DefaultConversationStore, method, real)
            await act()
        return found

    monkeypatch.setattr(DefaultConversationStore, method, reads)


async def test_a_run_that_saved_meanwhile_keeps_what_it_saved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chat = _Chat()
    await chat.met_the_limit()
    _once_the_stop_has_read(monkeypatch, "load", lambda: chat.run("r2", [_user("u2", "and then")]))
    status, _ = await chat.stop(_RESULT)

    told = [m.get("content") for m in (await chat.thread())[1]["messages"]]
    assert (status, told[-2:]) == (409, ["and then", "done"])


async def test_a_run_that_began_meanwhile_refuses_the_post(monkeypatch: pytest.MonkeyPatch) -> None:
    chat = _Chat(run_store=DefaultRunStore())
    await chat.met_the_limit()
    get = DefaultRunStore.get

    async def gets(self: Any, thread_id: str, *, request: Any) -> Any:
        state = await get(self, thread_id, request=request)
        monkeypatch.setattr(DefaultRunStore, "get", get)
        await _claimed(chat, "r2")
        return state

    monkeypatch.setattr(DefaultRunStore, "get", gets)

    assert (await chat.stop(_RESULT))[0] == 409


async def test_a_host_that_takes_the_record_out_meanwhile_refuses_the_post(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chat = _Chat()
    await chat.met_the_limit()
    kept = [m for m in await load_messages("t1") if m["role"] != "activity"]
    _once_the_stop_has_read(monkeypatch, "load", lambda: save_messages("t1", kept))

    assert (await chat.stop(_RESULT))[0] == 409


@pytest.mark.parametrize("method", ["exists", "load"])
@_STORES
async def test_a_thread_deleted_meanwhile_stays_deleted(
    monkeypatch: pytest.MonkeyPatch, stores: Any, method: str
) -> None:
    chat = _Chat(**stores)
    await chat.met_the_limit()
    gone = StoredConversation.objects.all().adelete
    _once_the_stop_has_read(monkeypatch, method, gone)

    assert await chat.stop(_RESULT) == (404, {"error": "not found"})
    assert not await StoredConversation.objects.aexists()


async def test_two_posts_at_once_store_one_result() -> None:
    chat = _Chat(run_store=DefaultRunStore())
    await chat.met_the_limit()
    answers = await asyncio.gather(chat.stop(_RESULT), chat.stop(_RESULT))

    messages = (await chat.thread())[1]["messages"]
    assert [status for status, _ in answers] == [200, 200]
    assert [m["role"] for m in messages].count("tool") == 1


async def test_another_reader_of_a_thread_stores_no_copy_of_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chat = _Chat()
    await chat.met_the_limit()
    load, owner = DefaultConversationStore.load, AuthedAsyncRequestFactory().get("/")

    async def loads(self: Any, thread_id: str, *, request: Any) -> Any:
        return await load(self, thread_id, request=owner)

    monkeypatch.setattr(DefaultConversationStore, "load", loads)

    assert await chat.stop(_RESULT, user=2) == (404, {"error": "not found"})
    assert await StoredConversation.objects.acount() == 1
