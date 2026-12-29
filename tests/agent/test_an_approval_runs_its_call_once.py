from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from django.utils import timezone
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models.stored_tool_effect import StoredToolEffect
from pydantic_ai import FunctionToolset
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.models.function import FunctionModel

from django_ag_ui import ScopedStepStore
from django_ag_ui.agent.django_agui_view import DjangoAGUIView
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.constants import RUN_LEASE
from tests.agent.test_a_resume_that_answers_an_open_call import (
    _APPROVED,
    _BROWSER,
    _PICKED,
    _PURGE,
    _WIPE,
    _answer,
    _asks,
    _Purges,
)
from tests.agent.test_agui_view import _drain, _registry
from tests.agent.test_an_approval_of_a_call_that_asks_again import _two_calls
from tests.agent.test_resumed_history_through_the_view import _frames, _user, _user_named

pytestmark = pytest.mark.django_db(transaction=True)

_ASKED = _user("u1", "purge it")
_POSTED = [_ASKED, _asks("c-purge", "purge", {"target": "old"})]
_DENIED = _answer("c-purge", approved=False)
_NOT_HELD = "no call is held for that answer"


def _scoped(store: Callable[[Any], Any]) -> Any:
    return ScopedStepStore(store, scope="inner")


_each_store = pytest.mark.parametrize("wrap", [lambda s: s, _scoped], ids=["plain", "scoped"])
_each_way = pytest.mark.parametrize("way", ["posted", "resumed"])


async def _thread(*calls: Any, wrap: Any = None, store: Any = DefaultStepStore, **o: Any) -> Any:
    """A mount with only a step store, whose run ``first`` ended on ``calls``."""
    options = {"step_store": (wrap or (lambda s: s))(store), "run_store": None, **o}
    thread = _Purges(await _user_named("approver"), *(calls or [_PURGE]), **options)
    await thread.post("first", _ASKED)
    assert thread.ran == []
    return thread


async def _answered(thread: _Purges, run_id: str, way: str, *answers: Any) -> Any:
    """The response to ``answers``, before anything reads the run's events."""
    given = list(answers) or [_APPROVED]
    if way == "resumed":
        return await thread.answered(run_id, answers=given, source="first")
    return await thread.answered(run_id, *_POSTED, answers=given)


async def _ended(response: Any) -> str:
    assert response.status_code == 200, response.content
    return _frames(await _drain(response))[-1]["type"]


def _refusal(response: Any) -> tuple[int, Any]:
    if response.streaming:
        return response.status_code, None
    return response.status_code, json.loads(response.content)


def _not_held(*calls: str) -> tuple[int, Any]:
    return 404, {"error": _NOT_HELD, "calls": list(calls or ["c-purge"]), "thread_id": "t1"}


class _Starts(AbstractCapability[Any]):
    """Stops a run at its start, before any call: fails it, or holds it until ``goes`` is set."""

    def __init__(self) -> None:
        self.fails = False
        self.goes: asyncio.Event | None = None
        self.reached = asyncio.Event()

    async def before_run(self, ctx: Any) -> None:
        if self.fails:
            raise RuntimeError("no start")
        if self.goes is not None:
            goes, self.goes = self.goes, None
            self.reached.set()
            await goes.wait()


class _Opens(FunctionToolset[Any]):
    """A toolset that cannot be opened while ``fails``, as a connector that is down cannot."""

    fails = False

    async def __aenter__(self) -> Any:
        if self.fails:
            raise RuntimeError("no connection")
        return await super().__aenter__()


async def _never_acts(_deps: Any) -> Any:
    raise RuntimeError("no principal")


async def _lapsed() -> None:
    """Let every claim's lease pass, as time does."""
    await _claims().aupdate(ended_at=timezone.now() - timedelta(seconds=1))


def _claims() -> Any:
    return StoredToolEffect.objects.filter(status__startswith="approval_")


class _MeetingStore(DefaultStepStore):
    """Holds the first two runs to read ``at`` until both have, so neither read sees the other."""

    at = ""
    met: asyncio.Barrier

    async def _meet(self, method: str) -> None:
        if type(self).at == method and not type(self).met.broken:
            type(self).at = method if type(self).met.n_waiting == 0 else ""
            async with asyncio.timeout(5):
                await type(self).met.wait()

    async def list_runs(self, **ids: Any) -> Any:
        runs = await super().list_runs(**ids)
        await self._meet("list_runs")
        return runs

    async def latest_snapshot(self, **ids: Any) -> Any:
        snapshot = await super().latest_snapshot(**ids)
        await self._meet("latest_snapshot")
        return snapshot


async def _at_once(thread: _Purges, way: str, *run_ids: str) -> list[int]:
    """Answer the call from two requests that have both read it as held before either goes on."""
    _MeetingStore.met = asyncio.Barrier(2)
    _MeetingStore.at = "latest_snapshot" if way == "resumed" else "list_runs"

    async def approve(run_id: str) -> int:
        response = await _answered(thread, run_id, way)
        if response.status_code == 200:
            await _drain(response)
        else:
            assert _refusal(response) == _not_held()
        return response.status_code

    codes = await asyncio.gather(*(approve(run_id) for run_id in run_ids))
    assert _MeetingStore.at == ""
    return sorted(codes)


@_each_way
@_each_store
async def test_two_approvals_at_the_same_moment_run_the_call_once(wrap: Any, way: str) -> None:
    thread = await _thread(wrap=wrap, store=_MeetingStore)

    codes = await _at_once(thread, way, "second", "third")

    assert (thread.ran, codes) == (["old"], [200, 404])


@_each_way
@_each_store
async def test_an_approval_taken_before_the_first_one_streams_is_refused(
    wrap: Any, way: str
) -> None:
    thread = await _thread(wrap=wrap)
    first = await _answered(thread, "second", way)

    second = await _answered(thread, "third", way)

    if second.status_code == 200:
        await _drain(second)
    assert (await _ended(first), thread.ran) == ("RUN_FINISHED", ["old"])
    assert _refusal(second) == _not_held()


@_each_way
async def test_two_approvals_sent_at_once_under_one_run_id_run_the_call_once(way: str) -> None:
    thread = await _thread(store=_MeetingStore)

    codes = await _at_once(thread, way, "second", "second")

    assert (thread.ran, codes) == (["old"], [200, 404])


@_each_way
@_each_store
async def test_an_approval_under_a_run_id_in_use_is_refused_before_it_is_taken(
    wrap: Any, way: str
) -> None:
    thread = await _thread(wrap=wrap)

    refused = await _answered(thread, "first", way)

    assert _refusal(refused) == (409, {"error": "that run id was used before", "run_id": "first"})
    assert (thread.ran, await _claims().aexists()) == ([], False)
    assert await _ended(await _answered(thread, "second", way)) == "RUN_FINISHED"
    assert thread.ran == ["old"]


@pytest.mark.parametrize("fails", [None, "purge"], ids=["ran", "failed"])
@_each_way
@_each_store
async def test_an_approval_resumed_again_after_the_call_ran_runs_nothing(
    wrap: Any, way: str, fails: str | None
) -> None:
    thread = await _thread(wrap=wrap)
    thread.fails = fails
    await _ended(await _answered(thread, "second", way))
    thread.fails = None
    asked = len(thread.seen)

    again = await _answered(thread, "third", "resumed")

    if again.status_code == 200:
        await _drain(again)
    assert thread.ran == ["old"]
    assert (_refusal(again), len(thread.seen)) == (_not_held(), asked)


@_each_way
@_each_store
async def test_an_approval_resumed_after_the_call_was_denied_runs_nothing(
    wrap: Any, way: str
) -> None:
    thread = await _thread(wrap=wrap)
    assert await _ended(await _answered(thread, "second", way, _DENIED)) == "RUN_FINISHED"
    await _claims().aupdate(ended_at=timezone.now() - timedelta(days=1))

    again = await _answered(thread, "third", "resumed")

    if again.status_code == 200:
        await _drain(again)
    assert (thread.ran, _refusal(again)) == ([], _not_held())


@pytest.mark.parametrize("at", ["hook", "toolset", "acting"])
@pytest.mark.parametrize("answer", [_APPROVED, _DENIED], ids=["approved", "denied"])
@_each_way
@_each_store
async def test_an_approval_whose_run_failed_before_the_call_can_be_given_again(
    wrap: Any, way: str, answer: Any, at: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = await _thread(wrap=wrap)
    starts, opens = _Starts(), _Opens()
    options = {**thread.options, "capabilities": [starts]}
    thread.view = DjangoAGUIView(
        _registry(), **{**options, "toolsets": [*options["toolsets"], opens]}
    )
    with monkeypatch.context() as patched:
        starts.fails, opens.fails = at == "hook", at == "toolset"
        if at == "acting":
            patched.setattr(thread.view, "_acting", lambda *_args: _never_acts)
        assert await _ended(await _answered(thread, "second", way, answer)) == "RUN_ERROR"
    starts.fails = opens.fails = False
    assert (thread.ran, await _claims().aexists()) == ([], False)

    assert await _ended(await _answered(thread, "third", way)) == "RUN_FINISHED"

    assert thread.ran == ["old"]


@_each_way
async def test_an_approval_is_free_by_the_time_the_client_hears_that_the_run_failed(
    way: str,
) -> None:
    starts = _Starts()
    thread = await _thread(capabilities=[starts])
    starts.fails = True

    response = await _answered(thread, "second", way)
    held = []
    async for chunk in response.streaming_content:
        held += [await _claims().aexists()] if b"RUN_ERROR" in chunk else []

    assert held == [False]


@_each_way
async def test_an_approval_whose_client_left_before_the_call_can_be_given_again(way: str) -> None:
    starts = _Starts()
    thread = await _thread(capabilities=[starts])
    starts.goes = asyncio.Event()
    reading = asyncio.ensure_future(_drain(await _answered(thread, "second", way)))
    await starts.reached.wait()
    assert await _claims().acount() == 1

    reading.cancel()
    await asyncio.gather(reading, return_exceptions=True)

    assert await _ended(await _answered(thread, "third", way)) == "RUN_FINISHED"
    assert thread.ran == ["old"]


@_each_way
async def test_a_client_that_leaves_between_two_events_gives_the_approval_back(way: str) -> None:
    starts = _Starts()
    thread = await _thread(capabilities=[starts])
    starts.goes = goes = asyncio.Event()
    stream = (await _answered(thread, "second", way))._iterator
    assert "RUN_STARTED" in str(await anext(stream))
    await starts.reached.wait()

    await stream.aclose()
    goes.set()

    assert (thread.ran, await _claims().aexists()) == ([], False)
    kept = DefaultStepStore(SimpleNamespace(user=thread.options["get_user"](None)))
    ended = [event.kind for event in await kept.list_events(run_id="second")]
    assert "run_completed" not in ended and thread.view._owners == set()
    assert await _ended(await _answered(thread, "third", way)) == "RUN_FINISHED"
    assert thread.ran == ["old"]


class _UnansweredStore(DefaultStepStore):
    """Makes the write named ``at``, and never says how it went."""

    at = ""
    made: asyncio.Event

    async def claim_approval(self, **claim: Any) -> bool:
        return await self._unanswered("claim", await super().claim_approval(**claim))

    async def settle_approval(self, **claim: Any) -> bool:
        return await self._unanswered("settle", await super().settle_approval(**claim))

    async def _unanswered(self, write: str, said: bool) -> bool:
        if write == self.at:
            self.made.set()
            await asyncio.Event().wait()
        return said


async def _left_at(write: str, asking: Callable[[], Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """The client of ``asking`` leaves while ``write`` has been made and not answered."""
    monkeypatch.setattr(_UnansweredStore, "at", write)
    monkeypatch.setattr(_UnansweredStore, "made", asyncio.Event(), raising=False)
    left = asyncio.ensure_future(asking())
    async with asyncio.timeout(5):
        await _UnansweredStore.made.wait()
    left.cancel()
    await asyncio.gather(left, return_exceptions=True)
    monkeypatch.setattr(_UnansweredStore, "at", "")


@pytest.mark.parametrize("elsewhere", [False, True], ids=["free", "taken-elsewhere"])
@_each_way
async def test_a_client_that_leaves_while_its_approval_is_claimed_holds_nothing(
    way: str, elsewhere: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = await _thread(store=_UnansweredStore)
    steps = DefaultStepStore(SimpleNamespace(user=thread.options["get_user"](None)))
    theirs = {"run_id": "first", "tool_call_id": "c-purge", "claimed_by": "elsewhere"}
    if elsewhere:
        assert await steps.claim_approval(**theirs, lease=RUN_LEASE)

    await _left_at("claim", lambda: _answered(thread, "second", way), monkeypatch)

    kept = [claim.idempotency_key async for claim in _claims()]
    assert kept == (["elsewhere"] if elsewhere else [])
    if elsewhere:
        assert await steps.release_approval(**theirs)
    assert await _ended(await _answered(thread, "third", way)) == "RUN_FINISHED"
    assert thread.ran == ["old"]


async def _left_settling(
    thread: _Purges, way: str, answer: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def give() -> None:
        await _drain(await _answered(thread, "second", way, answer))

    await _left_at("settle", give, monkeypatch)
    assert thread.ran == []


@_each_way
@_each_store
async def test_a_client_that_leaves_as_its_approval_is_settled_can_give_it_again(
    wrap: Any, way: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = await _thread(wrap=wrap, store=_UnansweredStore)
    await _left_settling(thread, way, _APPROVED, monkeypatch)

    assert await _ended(await _answered(thread, "third", way)) == "RUN_FINISHED"
    assert _refusal(await _answered(thread, "fourth", way)) == _not_held()
    assert thread.ran == ["old"]


@_each_way
@_each_store
async def test_a_client_that_leaves_as_its_denial_is_settled_leaves_the_call_denied(
    wrap: Any, way: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = await _thread(wrap=wrap, store=_UnansweredStore)
    await _left_settling(thread, way, _DENIED, monkeypatch)

    assert _refusal(await _answered(thread, "third", way)) == _not_held()
    assert thread.ran == []


class _UnreopenedStore(_UnansweredStore):
    """A step store with the three methods django-spec-agents 0.69.0 asked for."""

    reopen_approval = None


@_each_way
@_each_store
async def test_a_step_store_that_cannot_reopen_an_approval_leaves_it_used_up(
    wrap: Any, way: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    thread = await _thread(wrap=wrap, store=_UnreopenedStore)
    await _left_settling(thread, way, _APPROVED, monkeypatch)
    assert "could not give back" not in caplog.text

    assert _refusal(await _answered(thread, "third", way)) == _not_held()
    assert thread.ran == []


class _BreakingStore(DefaultStepStore):
    """Settles an approval, and fails before it says so."""

    breaks = False

    async def settle_approval(self, **claim: Any) -> bool:
        settled = await super().settle_approval(**claim)
        if self.breaks:
            raise RuntimeError("no database")
        return settled


@_each_way
@_each_store
async def test_an_approval_whose_settling_failed_can_be_given_again(
    wrap: Any, way: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = await _thread(wrap=wrap, store=_BreakingStore)
    with monkeypatch.context() as patched:
        patched.setattr(_BreakingStore, "breaks", True)
        assert await _ended(await _answered(thread, "second", way)) == "RUN_ERROR"
    assert thread.ran == []

    assert await _ended(await _answered(thread, "third", way)) == "RUN_FINISHED"
    assert thread.ran == ["old"]


class _Lingers(AbstractCapability[Any]):
    """Holds the run inside the first purge, once it has done its work."""

    def __init__(self) -> None:
        self.reached = asyncio.Event()

    async def wrap_tool_execute(self, ctx: Any, *, call: Any, args: Any, **kwargs: Any) -> Any:
        result = await kwargs["handler"](args)
        if call.tool_call_id == "c-purge":
            self.reached.set()
            await asyncio.Event().wait()
        return result


@_each_way
@_each_store
async def test_an_approval_whose_run_stopped_after_its_call_started_stays_used_up(
    wrap: Any, way: str
) -> None:
    lingers = _Lingers()
    thread = await _thread(wrap=wrap, capabilities=[lingers])
    reading = asyncio.ensure_future(_drain(await _answered(thread, "second", way)))
    async with asyncio.timeout(5):
        await lingers.reached.wait()

    reading.cancel()
    await asyncio.gather(reading, return_exceptions=True)

    assert _refusal(await _answered(thread, "third", way)) == _not_held()
    assert thread.ran == ["old"]


@_each_way
async def test_after_a_stop_in_the_first_of_two_sequential_calls_the_thread_approves_the_second(
    way: str,
) -> None:
    lingers = _Lingers()
    thread = await _thread(_PURGE, _WIPE, purge={"sequential": True}, capabilities=[lingers])
    reading = asyncio.ensure_future(_drain(await _both(way, thread, "second")))
    async with asyncio.timeout(5):
        await lingers.reached.wait()
    reading.cancel()
    await asyncio.gather(reading, return_exceptions=True)
    wipe = _answer("c-wipe", approved=True)

    second = await thread.answered("third", answers=[wipe], source="first")
    assert await _ended(second) == "RUN_ERROR"
    assert _refusal(await _both("resumed", thread, "fourth")) == _not_held("c-purge")
    posted = await thread.answered("fifth", _ASKED, _asks_both(), answers=[wipe])

    assert await _ended(posted) == "RUN_FINISHED"
    assert thread.ran == ["old", "logs"]


@pytest.mark.parametrize(
    ("seconds", "lease"), [(120, timedelta(seconds=120)), (0, RUN_LEASE)], ids=["bound", "unbound"]
)
@_each_way
async def test_the_claim_of_a_killed_worker_lapses_after_the_timeout_of_a_run(
    way: str, seconds: float, lease: timedelta
) -> None:
    config = build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=seconds)
    thread = await _thread(config=config)
    # Never read, so its run never starts, never ends and gives nothing back.
    assert (await _answered(thread, "killed", way)).status_code == 200

    claim = await _claims().aget()
    assert claim.ended_at - claim.started_at == lease
    assert _refusal(await _answered(thread, "second", way)) == _not_held()
    await _lapsed()

    assert await _ended(await _answered(thread, "third", way)) == "RUN_FINISHED"
    assert thread.ran == ["old"]


@_each_way
@_each_store
async def test_a_run_whose_approval_another_one_took_does_not_run_the_call(
    wrap: Any, way: str
) -> None:
    starts = _Starts()
    thread = await _thread(wrap=wrap, capabilities=[starts])
    starts.goes = goes = asyncio.Event()
    slow = asyncio.ensure_future(_drain(await _answered(thread, "second", way)))
    await starts.reached.wait()
    await _lapsed()
    assert await _ended(await _answered(thread, "third", way)) == "RUN_FINISHED"
    asked = len(thread.seen)

    goes.set()
    frames = _frames(await slow)

    assert (thread.ran, len(thread.seen)) == (["old"], asked)
    assert frames[-1]["type"] == "RUN_ERROR"
    assert "c-purge" not in json.dumps(frames[-1])
    effects = StoredToolEffect.objects.exclude(status__startswith="approval_")
    ran = [e.run_id async for e in effects.filter(tool_call_id="c-purge")]
    assert [run_id.removeprefix("inner:") for run_id in ran] == ["third"]


def _asks_both() -> dict[str, Any]:
    """The one message that asked for both purges, as a client posts it."""
    wipe = _asks("c-wipe", "purge", {"target": "logs"})["toolCalls"]
    return {**_POSTED[1], "toolCalls": [*_POSTED[1]["toolCalls"], *wipe]}


def _both(way: str, thread: _Purges, run_id: str) -> Any:
    answers = [_APPROVED, _answer("c-wipe", approved=True)]
    if way == "resumed":
        return thread.answered(run_id, answers=answers, source="first")
    return thread.answered(run_id, _ASKED, _asks_both(), answers=answers)


@_each_way
async def test_answers_that_cannot_all_be_taken_give_back_the_ones_that_were(way: str) -> None:
    thread = await _thread(_PURGE, _WIPE)
    steps = DefaultStepStore(SimpleNamespace(user=thread.options["get_user"](None)))
    wipe = {"run_id": "first", "tool_call_id": "c-wipe", "claimed_by": "elsewhere"}
    assert await steps.claim_approval(**wipe, lease=RUN_LEASE)

    assert _refusal(await _both(way, thread, "second")) == _not_held("c-wipe")

    assert [claim.idempotency_key async for claim in _claims()] == ["elsewhere"]
    assert await steps.release_approval(**wipe)
    assert await _ended(await _both(way, thread, "third")) == "RUN_FINISHED"
    assert sorted(thread.ran) == ["logs", "old"]


class _FailingStore(DefaultStepStore):
    """Fails on the claim of one call, and on giving any back while ``keeps``."""

    keeps = False

    async def claim_approval(self, *, tool_call_id: str, **claim: Any) -> bool:
        if tool_call_id == "c-wipe":
            raise RuntimeError("no database")
        return await super().claim_approval(tool_call_id=tool_call_id, **claim)

    async def release_approval(self, **claim: Any) -> bool:
        if self.keeps:
            raise RuntimeError("no database")
        return await super().release_approval(**claim)


@pytest.mark.parametrize("keeps", [False, True], ids=["given-back", "kept"])
@_each_way
async def test_a_claim_that_fails_part_way_gives_back_what_it_can(
    way: str, keeps: bool, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    thread = await _thread(_PURGE, _WIPE, store=_FailingStore)
    monkeypatch.setattr(_FailingStore, "keeps", keeps)

    with pytest.raises(RuntimeError, match="no database"):
        await _both(way, thread, "second")

    assert (await _claims().aexists(), thread.ran) == (keeps, [])
    assert ("could not give back the approval of c-purge" in caplog.text) is keeps


async def test_a_denial_is_settled_once_the_model_began_to_answer_it() -> None:
    thread = await _thread()
    talks, told = asyncio.Event(), asyncio.Event()

    async def _stream(messages: Any, _info: Any) -> Any:
        yield "I will "
        talks.set()
        await told.wait()

    options = {**thread.options, "model": FunctionModel(stream_function=_stream)}
    thread.view = DjangoAGUIView(_registry(), **options)
    reading = asyncio.ensure_future(_drain(await _answered(thread, "second", "resumed", _DENIED)))
    await talks.wait()
    reading.cancel()
    await asyncio.gather(reading, return_exceptions=True)
    await _lapsed()

    assert _refusal(await _answered(thread, "third", "resumed")) == _not_held()
    assert thread.ran == []


async def test_a_denial_beside_a_call_that_asks_again_is_settled() -> None:
    yes, no = _answer("c-1", approved=True), _answer("c-2", approved=False)
    thread, _ = await _two_calls("steps", yes, no, asks=2)

    assert [claim.status async for claim in _claims()] == ["approval_settled"] * 2
    assert (thread.ran, thread.wiped) == (["old"], [])


@_each_way
async def test_a_call_the_model_makes_after_the_approved_one_runs_as_ever(way: str) -> None:
    thread = await _thread()
    thread.script = [[("look", {}, "c-again")]]

    assert await _ended(await _answered(thread, "second", way)) == "RUN_FINISHED"

    results = [
        p.tool_call_id for m in thread.seen[-1] for p in m.parts if p.part_kind == "tool-return"
    ]
    assert results[-2:] == ["c-purge", "c-again"]


async def test_an_answer_to_no_held_call_under_a_run_id_in_use_still_ends_in_an_error() -> None:
    thread = await _thread()
    other = _asks("c-other", "purge", {"target": "logs"})

    denial = _answer("c-other", approved=False)
    response = await thread.answered("first", _ASKED, other, answers=[denial])

    assert await _ended(response) == "RUN_ERROR"


async def test_a_resume_that_answers_nothing_does_not_look_for_runs_that_did() -> None:
    listed: list[Any] = []

    class _Listing(DefaultStepStore):
        async def list_runs(self, **ids: Any) -> Any:
            listed.append(ids)
            return await super().list_runs(**ids)

    thread = await _thread(store=_Listing)
    listed.clear()

    await _ended(await thread.answered("second", _user("u2", "and"), source="first"))

    assert listed == []


async def test_a_denial_of_a_call_that_is_not_held_takes_nothing() -> None:
    thread = await _thread()
    other = _asks("c-other", "purge", {"target": "logs"})

    denial = _answer("c-other", approved=False)
    assert await _ended(await thread.answered("second", _ASKED, other, answers=[denial]))

    assert not await _claims().aexists()


async def test_a_browser_answer_alone_leaves_the_approval_beside_it_to_be_given() -> None:
    thread = await _thread(_PURGE, _BROWSER)
    await _ended(await thread.answered("second", _PICKED, source="first"))
    assert not await _claims().aexists()

    both = await thread.answered("third", _PICKED, answers=[_APPROVED], source="first")

    assert (await _ended(both), thread.ran) == ("RUN_FINISHED", ["old"])


class _ClaimlessStore(DefaultStepStore):
    """A custom step store that has no way to hand an approval to one run."""

    claim_approval = release_approval = settle_approval = None


@_each_store
async def test_a_step_store_that_hands_out_no_approvals_runs_two_sent_at_once(wrap: Any) -> None:
    thread = await _thread(wrap=wrap, store=_ClaimlessStore)
    responses = [await _answered(thread, run_id, "resumed") for run_id in ("second", "third")]
    assert [await _ended(response) for response in responses] == ["RUN_FINISHED"] * 2
    assert thread.ran == ["old", "old"]

    assert _refusal(await _answered(thread, "fourth", "resumed")) == _not_held()


async def test_a_step_store_that_hands_out_no_approvals_runs_a_call_after_its_denial() -> None:
    thread = await _thread(store=_ClaimlessStore)
    await _ended(await _answered(thread, "second", "resumed", _DENIED))

    await _ended(await _answered(thread, "third", "resumed"))

    assert thread.ran == ["old"]


@pytest.mark.parametrize("fails", [None, "purge"], ids=["ran", "failed"])
async def test_an_approval_that_ran_before_there_were_claims_is_not_run_again(
    fails: str | None,
) -> None:
    thread = await _thread()
    thread.fails = fails
    await _ended(await _answered(thread, "second", "resumed"))
    thread.fails = None
    await _claims().adelete()

    assert _refusal(await _answered(thread, "third", "resumed")) == _not_held()
    assert thread.ran == ["old"]


async def test_a_claim_on_a_call_is_not_read_as_a_call_that_ran() -> None:
    thread = await _thread()
    steps = DefaultStepStore(SimpleNamespace(user=thread.options["get_user"](None)))
    # Claims a later run of the thread keeps of its own, held and settled.
    await thread.post("other", _user("u2", "hello"), source="first")
    claim = {"run_id": "other", "tool_call_id": "c-purge", "claimed_by": "x"}
    assert await steps.claim_approval(**claim, lease=RUN_LEASE)
    assert await steps.settle_approval(**claim)

    assert await _ended(await _answered(thread, "second", "resumed")) == "RUN_FINISHED"

    assert thread.ran == ["old"]


@pytest.mark.parametrize("answer", [None, _APPROVED], ids=["no-answer", "not-held"])
async def test_a_resume_that_answers_no_held_call_takes_nothing(answer: Any) -> None:
    thread = await _thread(capabilities=[])
    await _ended(await _answered(thread, "second", "resumed"))
    answers = [] if answer is None else [answer]

    response = await thread.answered("third", _user("u2", "and"), answers=answers, source="second")

    assert response.status_code == 200
    await _drain(response)
    assert (thread.ran, await _claims().acount()) == (["old"], 1)
