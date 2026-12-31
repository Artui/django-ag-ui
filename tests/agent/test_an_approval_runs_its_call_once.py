from __future__ import annotations

import asyncio
import json
import re
import socket
import sys
from collections.abc import Callable
from datetime import timedelta
from types import ModuleType, SimpleNamespace
from typing import Any

import django
import pytest
import uvicorn
from asgiref.sync import markcoroutinefunction
from django.core.handlers.asgi import ASGIHandler
from django.test import override_settings
from django.urls import path as url
from django.utils import timezone
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models.stored_approval_claim import StoredApprovalClaim
from django_spec_agents.contrib.store.models.stored_conversation import StoredConversation
from django_spec_agents.contrib.store.models.stored_thread_run import StoredThreadRun
from django_spec_agents.contrib.store.models.stored_tool_effect import StoredToolEffect
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus
from pydantic_ai import FunctionToolset
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.models.function import FunctionModel

from django_ag_ui import ScopedStepStore
from django_ag_ui.agent.django_agui_view import DjangoAGUIView
from django_ag_ui.agent.run_owner import RunOwner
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
    _exchange,
    _Purges,
)
from tests.agent.test_agui_view import _drain, _post, _registry
from tests.agent.test_an_approval_of_a_call_that_asks_again import _Confirms, _two_calls
from tests.agent.test_child_session_browser_turn import (
    _approve,
    _delete_child,
    _greedy_model,
    _seed_child,
    _server,
    _turn,
)
from tests.agent.test_park_run import _DELETE_ARGS, _Calls, _interleaved
from tests.agent.test_queued_browser_start import (
    _approve_whole_thread,
    _parked_on_queue,
    _resume_on,
)
from tests.agent.test_resumed_history_through_the_view import (
    _PICK,
    _body,
    _frames,
    _user,
    _user_named,
)
from tests.authed_request_factory import AuthedAsyncRequestFactory

pytestmark = pytest.mark.django_db(transaction=True)

_ASKED = _user("u1", "purge it")
_POSTED = [_ASKED, _asks("c-purge", "purge", {"target": "old"})]
_DENIED = _answer("c-purge", approved=False)
_WIPED = _answer("c-wipe", approved=True)
_NOT_HELD = "no call is held for that answer"


def _scoped(store: Callable[[Any], Any]) -> Any:
    return ScopedStepStore(store, scope="inner")


_each_store = pytest.mark.parametrize("wrap", [lambda s: s, _scoped], ids=["plain", "scoped"])
_each_way = pytest.mark.parametrize("way", ["posted", "resumed"])
_each_mount = pytest.mark.parametrize("runs", [None, DefaultRunStore()], ids=["steps", "runs"])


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
    await _claims().aupdate(lease_expires_at=timezone.now() - timedelta(seconds=1))


def _claims() -> Any:
    return StoredApprovalClaim.objects.all()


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
    await _claims().aupdate(lease_expires_at=timezone.now() - timedelta(days=1))

    again = await _answered(thread, "third", "resumed")

    if again.status_code == 200:
        await _drain(again)
    assert (thread.ran, _refusal(again)) == ([], _not_held())


@pytest.mark.parametrize("at", ["hook", "toolset", "acting"])
@pytest.mark.parametrize("answer", [_APPROVED, _DENIED], ids=["approved", "denied"])
@_each_way
@_each_store
@_each_mount
async def test_an_approval_whose_run_failed_before_the_call_can_be_given_again(
    runs: Any, wrap: Any, way: str, answer: Any, at: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = await _thread(wrap=wrap, run_store=runs)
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


class _NextRequestStore(DefaultRunStore):
    """Sends ``next_request`` as soon as a run's end has freed its thread."""

    next_request: Callable[[], Any] | None = None
    answered: Any = None

    async def finish(self, *args: Any, **options: Any) -> bool:
        finished = await super().finish(*args, **options)
        if self.next_request is not None:
            send, self.next_request = self.next_request, None
            self.answered = await send()
        return finished


@_each_way
async def test_an_approval_is_free_by_the_time_its_failed_run_frees_the_thread(
    way: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs = _NextRequestStore()
    thread = await _thread(run_store=runs)
    # Whom the run acts as cannot be read, so it fails before the claim's own hook is entered.
    monkeypatch.setattr(thread.view, "_acting", lambda *_args: _never_acts)

    async def again() -> Any:
        monkeypatch.undo()
        response = await _answered(thread, "third", way)
        return await _ended(response) if response.streaming else _refusal(response)

    runs.next_request = again

    assert await _ended(await _answered(thread, "second", way)) == "RUN_ERROR"

    assert (runs.answered, thread.ran) == ("RUN_FINISHED", ["old"])


@pytest.mark.parametrize(("runs", "named"), [(None, None), (DefaultRunStore(), "first")])
async def test_a_posted_approval_given_back_names_the_run_that_asked_beside_a_run_store(
    runs: Any, named: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    starts = _Starts()
    thread = await _thread(run_store=runs, capabilities=[starts])
    starts.fails = True
    assert await _ended(await _answered(thread, "second", "posted")) == "RUN_ERROR"
    starts.fails = False
    session, parents = thread.view._session, []

    def seen(request: Any, run_input: Any, **options: Any) -> Any:
        parents.append(run_input.parent_run_id)
        return session(request, run_input, **options)

    monkeypatch.setattr(thread.view, "_session", seen)
    assert await _ended(await _answered(thread, "third", "posted")) == "RUN_FINISHED"

    assert (parents, thread.ran) == ([named], ["old"])


async def test_an_approval_under_asgi_runs_its_call_though_nothing_reads_the_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    thread = await _thread(run_store=DefaultRunStore())
    start, freed = RunOwner.start, []

    def started(self: RunOwner, *, outlives_caller: bool = False) -> Any:
        freed.append(outlives_caller)
        return start(self, outlives_caller=outlives_caller)

    monkeypatch.setattr(RunOwner, "start", started)
    body = json.loads(_body([], run_id="second", tools=[_PICK])) | {"resume": [_APPROVED]}
    request = AuthedAsyncRequestFactory().post(
        "/agent/", data=json.dumps(body), content_type="application/json"
    )

    response = await thread.view(request, resume_from="first")

    assert freed[:1] == [True]
    # A client that left before the body was sent: the taken approval is not left unused.
    assert response.status_code == 200
    for _ in range(500):
        if thread.ran:
            break
        await asyncio.sleep(0.01)
    assert thread.ran == ["old"]
    assert await _ended(response) == "RUN_FINISHED"


@_each_way
@_each_mount
async def test_an_approval_whose_client_left_before_the_call_can_be_given_again(
    runs: Any, way: str
) -> None:
    starts = _Starts()
    thread = await _thread(capabilities=[starts], run_store=runs)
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

    kept = [claim.claimed_by async for claim in _claims()]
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
@_each_mount
async def test_an_approval_whose_run_stopped_after_its_call_started_stays_used_up(
    runs: Any, wrap: Any, way: str
) -> None:
    lingers = _Lingers()
    thread = await _thread(wrap=wrap, capabilities=[lingers], run_store=runs)
    reading = asyncio.ensure_future(_drain(await _answered(thread, "second", way)))
    async with asyncio.timeout(5):
        await lingers.reached.wait()

    reading.cancel()
    await asyncio.gather(reading, return_exceptions=True)

    assert _refusal(await _answered(thread, "third", way)) == _not_held()
    assert thread.ran == ["old"]


async def _stopped_in_the_first(way: str, **options: Any) -> _Purges:
    """A thread whose run was stopped inside the first of two approved calls."""
    lingers = _Lingers()
    options = {"purge": {"sequential": True}, "capabilities": [lingers], **options}
    thread = await _thread(_PURGE, _WIPE, **options)
    reading = asyncio.ensure_future(_drain(await _both(way, thread, "second")))
    async with asyncio.timeout(5):
        await lingers.reached.wait()
    reading.cancel()
    await asyncio.gather(reading, return_exceptions=True)
    assert thread.ran == ["old"]
    return thread


def _posted(thread: _Purges, run_id: str, *answers: Any) -> Any:
    return thread.answered(run_id, _ASKED, _asks_both(), answers=answers)


@_each_way
@_each_mount
async def test_after_a_stop_in_the_first_of_two_sequential_calls_the_thread_approves_the_second(
    runs: Any, way: str
) -> None:
    thread = await _stopped_in_the_first(way, run_store=runs)

    second = await thread.answered("third", answers=[_WIPED], source="first")
    assert await _ended(second) == "RUN_ERROR"
    assert _refusal(await _both("resumed", thread, "fourth")) == _not_held("c-purge")

    assert await _ended(await _posted(thread, "fifth", _WIPED)) == "RUN_FINISHED"
    assert thread.ran == ["old", "logs"]
    assert _refusal(await _posted(thread, "sixth", _WIPED)) == _not_held("c-wipe")
    assert thread.ran == ["old", "logs"]


@_each_way
@_each_mount
async def test_after_a_stop_in_the_first_of_two_calls_the_first_is_not_approved_again(
    runs: Any, way: str
) -> None:
    thread = await _stopped_in_the_first(way, run_store=runs)

    assert _refusal(await _posted(thread, "third", _APPROVED)) == _not_held("c-purge")
    assert _refusal(await _posted(thread, "fourth", _APPROVED, _WIPED)) == _not_held("c-purge")
    assert thread.ran == ["old"]

    assert await _ended(await _posted(thread, "fifth", _WIPED)) == "RUN_FINISHED"
    assert thread.ran == ["old", "logs"]


async def test_after_a_stop_the_started_call_can_be_denied_as_the_second_is_approved() -> None:
    thread = await _stopped_in_the_first("posted", run_store=DefaultRunStore())

    assert await _ended(await _posted(thread, "third", _DENIED, _WIPED)) == "RUN_FINISHED"

    assert thread.ran == ["old", "logs"]


async def test_two_approvals_of_the_second_call_at_the_same_moment_run_it_once() -> None:
    thread = await _stopped_in_the_first("posted", store=_MeetingStore, run_store=DefaultRunStore())
    _MeetingStore.met, _MeetingStore.at = asyncio.Barrier(2), "list_runs"

    async def approve(run_id: str) -> int:
        response = await _posted(thread, run_id, _WIPED)
        if response.streaming:
            await _drain(response)
        return response.status_code

    codes = sorted(await asyncio.gather(approve("third"), approve("fourth")))

    assert _MeetingStore.at == ""
    assert (thread.ran, codes[0], codes[1] in (404, 409)) == (["old", "logs"], 200, True)


async def test_an_approval_read_as_held_before_another_run_used_it_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    thread = await _stopped_in_the_first("posted", run_store=DefaultRunStore())

    async def overtake(*_args: Any) -> None:
        assert await _ended(await _posted(thread, "third", _WIPED)) == "RUN_FINISHED"

    _interleaved(monkeypatch, "fourth", overtake)

    assert _refusal(await _posted(thread, "fourth", _WIPED)) == _not_held("c-wipe")
    assert thread.ran == ["old", "logs"]
    row = await StoredThreadRun.objects.aget()
    assert (row.status, row.last_run_id, row.active_run_id) == ("idle", "third", None)


@pytest.mark.parametrize("gone", [False, True], ids=["idle", "gone"])
async def test_with_no_run_known_since_the_one_that_asked_no_approval_is_given_back(
    gone: bool,
) -> None:
    thread = await _thread(run_store=DefaultRunStore())
    if gone:
        await StoredThreadRun.objects.all().adelete()
    else:
        await StoredThreadRun.objects.aupdate(status=ThreadRunStatus.IDLE, waiting=None)

    assert _refusal(await _answered(thread, "second", "posted")) == _not_held()

    assert thread.ran == []


@_each_way
async def test_a_run_store_beside_a_claimless_step_store_gives_no_approval_back(way: str) -> None:
    starts = _Starts()
    options = {"store": _ClaimlessStore, "run_store": DefaultRunStore()}
    thread = await _thread(capabilities=[starts], **options)
    starts.fails = True
    assert await _ended(await _answered(thread, "second", way)) == "RUN_ERROR"
    starts.fails = False

    assert _refusal(await _answered(thread, "third", "posted")) == _not_held()
    assert await _ended(await _answered(thread, "fourth", "resumed")) == "RUN_ERROR"

    assert thread.ran == []


async def test_a_thread_that_went_on_without_the_call_gives_no_approval_of_it_back() -> None:
    starts = _Starts()
    thread = await _thread(capabilities=[starts], run_store=DefaultRunStore())
    await thread.post("second", _user("u2", "never mind"))
    starts.fails = True
    await thread.post("third", _user("u3", "hello"))
    starts.fails = False

    assert _refusal(await _answered(thread, "fourth", "posted")) == _not_held()
    assert await _ended(await _answered(thread, "fifth", "resumed")) == "RUN_ERROR"

    assert thread.ran == []


@_each_mount
async def test_the_model_reads_a_browser_result_for_a_turn_whose_approval_was_given_back(
    runs: Any,
) -> None:
    starts = _Starts()
    thread = await _thread(_PURGE, _BROWSER, capabilities=[starts], run_store=runs)
    starts.fails = True
    both = await thread.answered("second", _PICKED, answers=[_APPROVED], source="first")
    assert await _ended(both) == "RUN_ERROR"
    starts.fails = False

    await _ended(await thread.answered("third", _PICKED, source="first"))

    assert (_exchange(thread.seen[-1])[-1], thread.ran) == (("result", "c-pick", "7"), [])


async def test_a_resume_that_answers_a_call_while_it_runs_is_told_of_the_run() -> None:
    lingers = _Lingers()
    thread = await _thread(capabilities=[lingers], run_store=DefaultRunStore())
    reading = asyncio.ensure_future(_drain(await _answered(thread, "second", "resumed")))
    async with asyncio.timeout(5):
        await lingers.reached.wait()

    code, body = _refusal(await _answered(thread, "third", "resumed"))

    assert (code, body["run_id"], thread.ran) == (409, "second", ["old"])
    reading.cancel()
    await asyncio.gather(reading, return_exceptions=True)


async def test_a_call_given_back_then_edited_and_asked_again_is_approved_as_it_was_streamed() -> (
    None
):
    starts = _Starts()
    user = await _user_named("approver")
    thread = _Confirms(user, run_store=DefaultRunStore(), capabilities=[starts])
    streamed = [_ASKED, _asks("c-1", "confirm", {"target": "old"})]
    yes = _answer("c-1", approved=True)
    await thread.post("first", _ASKED)
    starts.fails = True
    await thread.post("second", *streamed, answers=[yes])
    starts.fails = False
    edited = _answer("c-1", approved=True, editedArgs={"target": "older"})
    await thread.post("third", *streamed, answers=[edited])

    await thread.post("fourth", *streamed, answers=[yes])

    assert thread.ran == ["older", "older"]


async def test_a_step_store_that_hands_out_no_approvals_gives_none_back_beside_a_run_store() -> (
    None
):
    thread = await _stopped_in_the_first(
        "posted", store=_ClaimlessStore, run_store=DefaultRunStore()
    )

    assert _refusal(await _posted(thread, "third", _WIPED)) == _not_held("c-wipe")
    resumed = await thread.answered("fourth", answers=[_WIPED], source="first")
    assert await _ended(resumed) == "RUN_ERROR"

    assert thread.ran == ["old"]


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
    assert claim.lease_expires_at - claim.claimed_at == lease
    assert _refusal(await _answered(thread, "second", way)) == _not_held()
    await _lapsed()

    assert await _ended(await _answered(thread, "third", way)) == "RUN_FINISHED"
    assert thread.ran == ["old"]


@_each_way
@_each_store
@_each_mount
async def test_a_run_whose_approval_another_one_took_does_not_run_the_call(
    runs: Any, wrap: Any, way: str
) -> None:
    starts = _Starts()
    thread = await _thread(wrap=wrap, capabilities=[starts], run_store=runs)
    starts.goes = goes = asyncio.Event()
    slow = asyncio.ensure_future(_drain(await _answered(thread, "second", way)))
    await starts.reached.wait()
    # The thread's lease lapses long before the claim, which is what then holds the approval.
    lapsed = timezone.now() - timedelta(seconds=1)
    await StoredThreadRun.objects.aupdate(lease_expires_at=lapsed)
    assert _refusal(await _answered(thread, "early", way)) == _not_held()
    await StoredThreadRun.objects.filter(active_run_id="second").aupdate(lease_expires_at=lapsed)
    await _lapsed()
    assert await _ended(await _answered(thread, "third", way)) == "RUN_FINISHED"
    asked = len(thread.seen)

    goes.set()
    frames = _frames(await slow)

    assert (thread.ran, len(thread.seen)) == (["old"], asked)
    assert frames[-1]["type"] == "RUN_ERROR"
    assert "c-purge" not in json.dumps(frames[-1])
    effects = StoredToolEffect.objects.filter(tool_call_id="c-purge")
    ran = [effect.run_id async for effect in effects]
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

    assert [claim.claimed_by async for claim in _claims()] == ["elsewhere"]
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


@_each_way
@_each_mount
async def test_a_denial_is_settled_once_the_model_began_to_answer_it(runs: Any, way: str) -> None:
    thread = await _thread(run_store=runs)
    talks, told = asyncio.Event(), asyncio.Event()

    async def _stream(messages: Any, _info: Any) -> Any:
        yield "I will "
        talks.set()
        await told.wait()

    options = {**thread.options, "model": FunctionModel(stream_function=_stream)}
    thread.view = DjangoAGUIView(_registry(), **options)
    reading = asyncio.ensure_future(_drain(await _answered(thread, "second", way, _DENIED)))
    await talks.wait()
    reading.cancel()
    await asyncio.gather(reading, return_exceptions=True)
    await _lapsed()

    assert _refusal(await _answered(thread, "third", way)) == _not_held()
    assert thread.ran == []


async def test_a_denial_beside_a_call_that_asks_again_is_settled() -> None:
    yes, no = _answer("c-1", approved=True), _answer("c-2", approved=False)
    thread, _ = await _two_calls("steps", yes, no, asks=2)

    assert [claim.settled_at is not None async for claim in _claims()] == [True] * 2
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


async def _leaves_the_socket(view: Any, user: Any, body: bytes, path: str, left: Any) -> None:
    """Post ``body`` to a real server, and close the connection once ``left`` is set."""

    class _SignedIn:
        async_capable = True
        sync_capable = False

        def __init__(self, get_response: Any) -> None:
            markcoroutinefunction(self)
            self.get_response = get_response

        async def __call__(self, request: Any) -> Any:
            request.user = user
            return await self.get_response(request)

    urlconf = ModuleType("left_socket_urls")
    vars(urlconf)["SignedIn"] = _SignedIn
    vars(urlconf)["urlpatterns"] = [
        url("agent/", view),
        url("agent/resume/<str:resume_from>/", view),
    ]
    sys.modules[urlconf.__name__] = urlconf
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    middleware = [f"{urlconf.__name__}.SignedIn"]
    with override_settings(ROOT_URLCONF=urlconf, MIDDLEWARE=middleware):
        server = uvicorn.Server(uvicorn.Config(ASGIHandler(), lifespan="off", log_level="warning"))
        serving = asyncio.ensure_future(server.serve(sockets=[listener]))
        try:
            while not server.started:
                await asyncio.sleep(0.01)
            _, writer = await asyncio.open_connection(*listener.getsockname())
            head = f"POST {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {len(body)}\r\n"
            writer.write(head.encode() + b"Content-Type: application/json\r\n\r\n" + body)
            await asyncio.wait_for(left.wait(), 10)
            writer.close()
            async with asyncio.timeout(10):
                while view._owners:
                    await asyncio.sleep(0.01)
        finally:
            server.should_exit = True
            await serving
            listener.close()
            del sys.modules[urlconf.__name__]


@pytest.mark.skipif(django.VERSION < (5, 0), reason="4.2 reads no disconnect while streaming")
@pytest.mark.parametrize("again", ["posted", "resumed"])
@_each_way
async def test_an_approval_whose_client_closed_its_connection_before_the_call_can_be_given_again(
    way: str, again: str
) -> None:
    starts = _Starts()
    thread = await _thread(capabilities=[starts], run_store=DefaultRunStore())
    starts.goes = asyncio.Event()
    messages = _POSTED if way == "posted" else []
    body = {**json.loads(_body(messages, run_id="second", tools=[_PICK])), "resume": [_APPROVED]}
    path = "/agent/" if way == "posted" else "/agent/resume/first/"

    await _leaves_the_socket(
        thread.view, _post(b"").user, json.dumps(body).encode(), path, starts.reached
    )

    row = await StoredThreadRun.objects.aget()
    assert (row.status, row.last_run_id) == ("idle", "second")
    assert (thread.ran, await _claims().aexists()) == ([], False)
    assert await _ended(await _answered(thread, "third", again)) == "RUN_FINISHED"
    assert thread.ran == ["old"]


@pytest.mark.parametrize("text", ["purge it", "purge it now"], ids=["unchanged", "edited"])
@pytest.mark.parametrize("answer", [_APPROVED, _DENIED], ids=["approved", "denied"])
@_each_mount
async def test_a_resume_that_sends_the_prompt_of_the_call_it_answers_is_refused(
    runs: Any, answer: Any, text: str
) -> None:
    thread = await _thread(run_store=runs)
    row = thread.row

    response = await thread.answered("second", _user("u1", text), answers=[answer], source="first")

    error = "a prompt sent again takes back the call it asked for"
    body = {"error": error, "calls": ["c-purge"], "thread_id": "t1"}
    assert _refusal(response) == (400, body)
    assert (thread.ran, thread.row, await _claims().aexists()) == ([], row, False)
    assert await _ended(await _answered(thread, "third", "resumed")) == "RUN_FINISHED"
    assert thread.ran == ["old"]


@_each_way
@_each_mount
async def test_an_edited_prompt_sent_with_the_call_is_read_by_a_post_and_not_by_a_resume(
    runs: Any, way: str
) -> None:
    thread = await _thread(run_store=runs)
    source = {"source": "first"} if way == "resumed" else {}
    edited = [_user("u1", "purge it now"), _POSTED[1]]

    response = await thread.answered("second", *edited, answers=[_APPROVED], **source)

    assert (await _ended(response), thread.ran) == ("RUN_FINISHED", ["old"])
    kept = "purge it" if way == "resumed" else "purge it now"
    assert [m["content"] for m in thread.row if m["role"] == "user"] == [kept]


async def test_a_detached_run_keeps_its_approval_when_its_client_leaves() -> None:
    starts = _Starts()
    config = build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=60)
    thread = await _thread(capabilities=[starts], run_store=DefaultRunStore(), config=config)
    starts.goes = goes = asyncio.Event()
    body = {**json.loads(_body([], run_id="second")), "resume": [_APPROVED]}
    detached = json.dumps({**body, "forwardedProps": {"detach": True}}).encode()
    request = AuthedAsyncRequestFactory().post("/", detached, content_type="application/json")
    reading = asyncio.ensure_future(_drain(await thread.view(request, resume_from="first")))
    await starts.reached.wait()

    reading.cancel()
    await asyncio.gather(reading, return_exceptions=True)
    assert await _claims().acount() == 1
    goes.set()
    async with asyncio.timeout(5):
        while not await StoredThreadRun.objects.filter(status="idle").aexists():
            await asyncio.sleep(0.01)

    assert thread.ran == ["old"]


async def _queued(way: str, server: Any, stop: Any, run_id: str) -> Any:
    if way == "resumed":
        return await _resume_on(server, stop, run_id)
    return await _approve_whole_thread(server, stop, run_id)


@_each_way
async def test_an_approval_whose_queued_run_failed_before_the_call_can_be_queued_again(
    way: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _Calls("delete_thing", _DELETE_ARGS)
    server, queue, stop = await _parked_on_queue(calls)
    with monkeypatch.context() as patched:
        patched.setattr(server._view, "_acting", lambda *_args: _never_acts)
        assert (await _queued(way, server, stop, "r-fails")).status_code == 200
        await queue.work()
    assert (calls.ran, await _claims().aexists()) == ([], False)

    assert (await _queued(way, server, stop, "r-again")).status_code == 200
    await queue.work()

    assert calls.ran == ["widget-1"]
    refused = await _queued(way, server, stop, "r-late")
    assert (refused.status_code, calls.ran) == (404, ["widget-1"])


@_each_way
async def test_a_queued_run_whose_approval_another_one_holds_does_not_run_the_call(
    way: str,
) -> None:
    calls = _Calls("delete_thing", _DELETE_ARGS)
    server, queue, stop = await _parked_on_queue(calls)
    assert (await _queued(way, server, stop, "r-queued")).status_code == 200
    steps = DefaultStepStore(server.headless_request(_post(b"").user))
    claim = {"run_id": stop.run_id, "tool_call_id": "call-1", "claimed_by": "elsewhere"}
    assert await steps.claim_approval(**claim, lease=RUN_LEASE)

    with pytest.raises(LookupError, match="another run took the approval"):
        await queue.work()

    assert calls.ran == []
    assert [claim.claimed_by async for claim in _claims()] == ["elsewhere"]


async def _delete_only_the_conversation(_server: Any) -> None:
    """Delete the thread as a conversation store of a host's own does, which leaves its runs."""
    await StoredConversation.objects.all().adelete()


@pytest.mark.parametrize(
    ("delete", "expected", "error"),
    [
        (_delete_child, 404, "no resumable run|no call is held"),
        (_delete_only_the_conversation, 409, "that thread cannot be run"),
    ],
)
@pytest.mark.parametrize("route", ["resume", "endpoint"])
async def test_an_approval_given_back_on_a_deleted_thread_is_refused(
    route: str, delete: Any, expected: int, error: str
) -> None:
    calls: list[str] = []
    await _seed_child("t-child")
    server = _server(calls, [], model=_greedy_model([]), step_store=DefaultStepStore)
    assert '"type":"interrupt"' in await _turn(server, "t-child")
    # As a run that was stopped before the call leaves the thread.
    stopped = {"status": ThreadRunStatus.IDLE, "waiting": None, "last_run_id": "stopped"}
    await StoredThreadRun.objects.aupdate(**stopped)
    await delete(server)

    status, body = await _approve(server, route)

    assert (status, calls) == (expected, [])
    assert re.search(error, body)
