from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

import pytest
from django_spec_agents import RunNotParkedError
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models import StoredConversation, StoredThreadRun
from django_spec_agents.persistence.types.run_outcome import RunOutcome

from django_ag_ui.agent import utils
from django_ag_ui.agent.utils import claim_thread
from django_ag_ui.constants import STOP_CLAIM_PREFIX
from tests.agent.test_a_run_that_met_the_round_limit import _RESULT, _STORES, _Chat, _claimed
from tests.agent.test_resumed_history_through_the_view import _user
from tests.authed_request_factory import AuthedAsyncRequestFactory

pytestmark = pytest.mark.django_db(transaction=True)


def _before_the_stop_saves(monkeypatch: pytest.MonkeyPatch, act: Any) -> None:
    """Run ``act`` where the stop post has checked everything and goes on to save."""
    save = DefaultConversationStore.save

    async def saves(self: Any, conversation: Any, *, request: Any) -> None:
        if request.method == "PATCH":
            await act()
        await save(self, conversation, request=request)

    monkeypatch.setattr(DefaultConversationStore, "save", saves)


def _once_the_stop_has_read(monkeypatch: pytest.MonkeyPatch, act: Any) -> None:
    """Run ``act`` where the stop post has read the thread and has yet to look at it."""
    load = DefaultConversationStore.load

    async def loads(self: Any, thread_id: str, *, request: Any) -> Any:
        stored = await load(self, thread_id, request=request)
        if request.method == "PATCH":
            monkeypatch.setattr(DefaultConversationStore, "load", load)
            await act()
        return stored

    monkeypatch.setattr(DefaultConversationStore, "load", loads)


@pytest.mark.parametrize("resumes", [False, True])
async def test_a_run_that_starts_meanwhile_keeps_what_it_saved(
    monkeypatch: pytest.MonkeyPatch, resumes: bool
) -> None:
    chat = _Chat(run_store=DefaultRunStore(), step_store=DefaultStepStore)
    await chat.met_the_limit()
    begun: list[asyncio.Task[None]] = []
    sent = [*([_RESULT] if resumes else []), _user("u2", "and then")]

    async def start() -> None:
        begun.append(
            asyncio.create_task(chat.run("r2", sent, **({"source": "r1"} if resumes else {})))
        )
        await asyncio.wait(begun, timeout=0.5)

    _before_the_stop_saves(monkeypatch, start)
    status, _ = await chat.stop(_RESULT)
    await begun[0]

    told = [m.get("content") for m in (await chat.thread())[1]["messages"]]
    assert (status, told[-2:]) == (200, ["and then", "done"])


@_STORES
async def test_a_thread_deleted_meanwhile_stays_deleted(
    monkeypatch: pytest.MonkeyPatch, stores: Any
) -> None:
    chat = _Chat(**stores)
    await chat.met_the_limit()
    _once_the_stop_has_read(monkeypatch, lambda: StoredConversation.objects.all().adelete())

    assert await chat.stop(_RESULT) == (404, {"error": "not found"})
    assert not await StoredConversation.objects.aexists()


async def test_the_thread_is_as_its_run_left_it_after_the_post() -> None:
    chat = _Chat(run_store=DefaultRunStore())
    await chat.met_the_limit()
    fields = ("status", "reason", "waiting", "last_run_id", "active_run_id")
    before = await StoredThreadRun.objects.values(*fields).aget()
    await chat.stop(_RESULT)

    assert await StoredThreadRun.objects.values(*fields).aget() == before


async def test_a_run_that_fails_as_the_post_arrives_met_no_limit() -> None:
    chat = _Chat()
    await chat.met_the_limit()
    chat = _Chat(run_store=DefaultRunStore())
    request = await _claimed(chat, "r1")
    posted = asyncio.create_task(chat.stop(_RESULT))
    await asyncio.sleep(0.1)
    await DefaultRunStore().finish("t1", "r1", RunOutcome.ERROR, request=request)

    assert (await posted)[0] == 409


async def test_two_posts_at_once_store_one_result() -> None:
    chat = _Chat(run_store=DefaultRunStore())
    await chat.met_the_limit()
    answers = await asyncio.gather(chat.stop(_RESULT), chat.stop(_RESULT))

    messages = (await chat.thread())[1]["messages"]
    assert [status for status, _ in answers] == [200, 200]
    assert [m["role"] for m in messages].count("tool") == 1


async def test_a_run_that_takes_the_thread_first_refuses_the_post(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chat = _Chat(run_store=DefaultRunStore())
    await chat.met_the_limit()
    claim = DefaultRunStore.claim

    async def claims(self: Any, thread_id: str, run_id: str, **options: Any) -> Any:
        monkeypatch.setattr(DefaultRunStore, "claim", claim)
        await _claimed(chat, "r2")
        return await claim(self, thread_id, run_id, **options)

    monkeypatch.setattr(DefaultRunStore, "claim", claims)

    assert (await chat.stop(_RESULT))[0] == 409


@pytest.mark.parametrize("resumes", [None, "r1"])
async def test_a_start_is_refused_when_a_stop_post_never_lets_go(
    monkeypatch: pytest.MonkeyPatch, resumes: str | None
) -> None:
    monkeypatch.setattr(utils, "_STOP_WAIT_SECONDS", 0.05)
    chat = _Chat(run_store=DefaultRunStore())
    await chat.met_the_limit()
    request = await _claimed(chat, f"{STOP_CLAIM_PREFIX}1")
    lease = timedelta(minutes=5)
    start = claim_thread(
        DefaultRunStore(), "t1", "r2", request=request, lease=lease, resumes=resumes
    )

    if resumes is None:
        assert not (await start).claimed
        return
    with pytest.raises(RunNotParkedError):
        await start


async def test_a_store_that_cannot_let_go_is_not_claimed_for_a_post() -> None:
    await _Chat(run_store=DefaultRunStore()).met_the_limit()
    claimed: list[str] = []

    class Plain:
        async def get(self, thread_id: str, *, request: Any) -> Any:
            return await DefaultRunStore().get(thread_id, request=request)

        async def claim(self, thread_id: str, run_id: str, **_: Any) -> None:
            claimed.append(run_id)

    assert (await _Chat(run_store=Plain()).stop(_RESULT))[0] == 200
    assert claimed == []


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


async def test_a_run_that_fails_right_after_the_post_looked_met_no_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _Chat().met_the_limit()
    chat = _Chat(run_store=DefaultRunStore())
    owner = await _claimed(chat, "r1")
    get = DefaultRunStore.get

    async def gets(self: Any, thread_id: str, *, request: Any) -> Any:
        state = await get(self, thread_id, request=request)
        monkeypatch.setattr(DefaultRunStore, "get", get)
        await self.finish("t1", "r1", RunOutcome.ERROR, request=owner)
        return state

    monkeypatch.setattr(DefaultRunStore, "get", gets)

    assert (await chat.stop(_RESULT))[0] == 409


async def test_a_post_waits_for_another_to_let_go() -> None:
    chat = _Chat(run_store=DefaultRunStore())
    await chat.met_the_limit()
    other = f"{STOP_CLAIM_PREFIX}1"
    request = await _claimed(chat, other)
    posted = asyncio.create_task(chat.stop(_RESULT))
    await asyncio.sleep(0.1)
    await DefaultRunStore().release("t1", other, request=request)

    assert (await posted)[0] == 200


async def test_a_post_to_no_thread_claims_nothing() -> None:
    claimed: list[str] = []

    class Counts(DefaultRunStore):
        async def claim(self, thread_id: str, run_id: str, **options: Any) -> Any:
            claimed.append(thread_id)
            return await super().claim(thread_id, run_id, **options)

    assert (await _Chat(run_store=Counts()).stop(_RESULT))[0] == 404
    assert claimed == []
