from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.persistence.types.run_end_reason import RunEndReason
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus

from django_ag_ui.agent import run_owner
from django_ag_ui.mentions.posted_mentions import posted_mentions
from tests.authed_request_factory import AuthedAsyncRequestFactory
from tests.mentions.people import People, reference, said
from tests.mentions.test_a_mount_tells_its_agent_of_mentions import RESOLVED, _Mount
from tests.mentions.test_mentions_reach_the_run import _Model, _session

pytestmark = pytest.mark.django_db(transaction=True)

_LIMIT = 60


def _pass_the_run_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """Move the event loop's clock on by ``_LIMIT``, so a run limit of that long passes now."""
    loop = asyncio.get_running_loop()
    now = loop.time
    monkeypatch.setattr(loop, "time", lambda: now() + _LIMIT)


class _Hung:
    """A ``resolve`` that waits for ``release``, and says when it was asked and when cut short."""

    def __init__(self) -> None:
        self.asked = asyncio.Event()
        self.release = asyncio.Event()
        self.count = 0
        self.cut = 0

    async def resolve(self, request: Any, refs: Any) -> Any:
        self.count += 1
        self.asked.set()
        try:
            await self.release.wait()
        except asyncio.CancelledError:
            self.cut += 1
            raise
        return {(ref.kind, ref.id): "Ana Silva, head of sales" for ref in refs}


async def _drain(response: Any) -> None:
    async for _ in response:
        pass


async def _settled(request: Any) -> Any:
    state = await DefaultRunStore().get("t1", request=request)
    assert state is not None
    return state


@pytest.mark.parametrize("delivery", ["instructions", "tool"])
async def test_a_cancel_settles_a_run_whose_resolve_is_still_out(
    delivery: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(run_owner, "_WATCH_SECONDS", 0.01)
    hung = _Hung()
    mount = _Mount(People(), delivery, hung.resolve)
    cancel = next(p for p in mount.server.urls[0] if p.name == "thread_cancel").callback
    response = await mount.start("r1", said("m1", reference()))
    drained = asyncio.ensure_future(_drain(response))
    try:
        await asyncio.wait_for(hung.asked.wait(), 3)

        answered = await cancel(AuthedAsyncRequestFactory().post("/agent/"), thread_id="t1")
        await asyncio.wait_for(drained, 3)
    finally:
        hung.release.set()
        drained.cancel()

    assert answered.status_code == 202
    state = await _settled(AuthedAsyncRequestFactory().get("/"))
    assert (state.status, state.active_run_id, state.reason) == (ThreadRunStatus.IDLE, None, None)
    assert hung.cut == 1


@pytest.mark.parametrize("delivery", ["instructions", "tool"])
async def test_a_run_timeout_settles_a_run_whose_resolve_is_still_out(
    delivery: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    hung = _Hung()
    mount = _Mount(People(), delivery, hung.resolve, run_timeout_seconds=_LIMIT)
    response = await mount.start("r1", said("m1", reference()))
    drained = asyncio.ensure_future(_drain(response))
    try:
        await asyncio.wait_for(hung.asked.wait(), 10)

        _pass_the_run_limit(monkeypatch)
        await asyncio.wait_for(drained, 3)
    finally:
        hung.release.set()
        drained.cancel()

    state = await _settled(AuthedAsyncRequestFactory().get("/"))
    assert (state.status, state.active_run_id) == (ThreadRunStatus.IDLE, None)
    assert state.reason is RunEndReason.TIMED_OUT
    assert hung.count == 1
    assert hung.cut == 1


async def test_two_calls_in_one_response_ask_resolve_once() -> None:
    hung = _Hung()
    hung.release.set()
    mount = _Mount(People(), "tool", hung.resolve, calls=2)

    told = await mount.run("r1", said("m1", reference()))

    assert RESOLVED in told
    assert hung.count == 1


def _told_once(hung: _Hung) -> Callable[[], Any]:
    model = _Model()
    session = _session(model, [said("m1", reference())], People().source(resolve=hung.resolve))
    refs = posted_mentions(session._told_messages())
    return session._mentioned_context(refs)


async def test_a_waiter_behind_a_cancelled_first_ask_resolves_for_itself() -> None:
    hung = _Hung()
    told = _told_once(hung)
    first = asyncio.ensure_future(told())
    await asyncio.wait_for(hung.asked.wait(), 3)
    second = asyncio.ensure_future(told())
    await asyncio.sleep(0)

    first.cancel()
    await asyncio.sleep(0)
    hung.release.set()
    block = await asyncio.wait_for(second, 3)

    assert hung.count == 2
    assert block is not None
    assert "head of sales" in block
    assert await told() == block
    assert hung.count == 2
