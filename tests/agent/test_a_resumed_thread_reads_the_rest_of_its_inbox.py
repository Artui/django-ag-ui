from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.utils import timezone
from django_spec_agents.child_sessions.drain_inbound import DrainInbound
from django_spec_agents.child_sessions.types.inbound_kind import InboundKind
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_inbound_queue import DefaultInboundQueue
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from pydantic_ai.exceptions import CallDeferred
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from django_ag_ui import AGUIServer, ToolRegistry, tool
from django_ag_ui.agent.agui_headless_runner import AGUIHeadlessRunner
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.agent.job_clock import JobClock
from tests.authed_request_factory import authenticated_user
from tests.move_the_clock_on import move_the_clock_on

_Turn = Callable[[], Awaitable[Any]]
_HERE = ThreadRef("t-planner", "planner")
_PARKED, _DONE = RunOutcome.WAITING, RunOutcome.COMPLETED


class _Runs(DefaultRunStore):
    """Records how each run ended."""

    def __init__(self) -> None:
        super().__init__()
        self.ended: list[RunOutcome] = []

    async def finish(self, thread_id: str, run_id: str, outcome: RunOutcome, **kwargs: Any) -> Any:
        self.ended.append(outcome)
        return await super().finish(thread_id, run_id, outcome, **kwargs)


class _Planner:
    """One thread whose model takes ``turns`` in order, then says "done"; ``read`` is its input."""

    def __init__(self, *turns: _Turn) -> None:
        self.user = authenticated_user()
        self.turns = list(turns)
        self.runs, self.store = _Runs(), DefaultConversationStore()
        self.skipped = timedelta()
        self.queue = DefaultInboundQueue(clock=self._now)
        self.read: list[str] = []
        registry = ToolRegistry()

        @tool(registry)
        def ask() -> str:
            """Ask a question."""
            raise CallDeferred(kind="question")

        @tool(registry)
        def look() -> str:
            """Look something up."""
            return "looked"

        self.server = AGUIServer(
            registry,
            model=FunctionModel(stream_function=self._answer),
            csrf_exempt=True,
            conversation_store=self.store,
            step_store=DefaultStepStore,
            run_store=self.runs,
            capabilities=[DrainInbound(self.queue, "planner")],
            config=build_ag_ui_config(heartbeat_seconds=0),
            id="planner",
            inbound_queue=self.queue,
        )
        self.request = self.server.headless_request(self.user)

    def _now(self) -> datetime:
        return timezone.now() + self.skipped

    async def _answer(self, messages: list[Any], info: AgentInfo) -> Any:
        self.read = [_text(part) for message in messages for part in message.parts]
        yield await self.turns.pop(0)() if self.turns else "done"

    async def tell(self, kind: InboundKind, text: str) -> None:
        await self.queue.enqueue(_HERE, kind, {"text": text}, request=self.request)

    async def run(self, *, timeout: float = 5, **options: Any) -> RunOutcome:
        stop = await AGUIHeadlessRunner(self.server).run_to_first_stop(
            "planner", "go", self.user, timeout=timeout, thread_id=_HERE.thread_id, **options
        )
        return stop.outcome

    def work(self, **options: Any) -> RunOutcome:
        """`run` as a worker does it: from sync code, on a loop that closes behind it."""
        return async_to_sync(self.run)(**options)

    def unread(self) -> list[str]:
        pending = async_to_sync(self.queue.pending)(_HERE, request=self.request)
        return [message.body["text"] for message in pending]


def _text(part: Any) -> str:
    content = getattr(part, "content", "")
    return (
        content if isinstance(content, str) else "".join(getattr(c, "content", "") for c in content)
    )


def _calls(name: str) -> dict[int, DeltaToolCall]:
    return {0: DeltaToolCall(name=name, json_args="{}", tool_call_id=f"c-{time.monotonic_ns()}")}


@pytest.mark.django_db(transaction=True)
def test_a_report_beside_the_answer_that_resumes_a_thread_is_read() -> None:
    async def asks() -> Any:
        await planner.tell(InboundKind.ANSWER, "blue")
        await planner.tell(InboundKind.REPORT, "the report")
        return _calls("ask")

    planner = _Planner(asks)

    assert planner.work() is _PARKED

    assert planner.unread() == []
    assert (planner.read.count("blue"), planner.read.count("the report")) == (1, 1)
    assert planner.runs.ended == [_PARKED, _DONE, _DONE]


@pytest.mark.django_db(transaction=True)
def test_a_resumed_run_longer_than_the_pairing_lease_gets_its_answer_once() -> None:
    async def asks() -> Any:
        await planner.tell(InboundKind.ANSWER, "blue")
        return _calls("ask")

    async def looks() -> Any:
        planner.skipped = timedelta(seconds=31)
        return _calls("look")

    planner = _Planner(asks, looks)

    planner.work()

    assert planner.read.count("blue") == 1
    assert planner.runs.ended == [_PARKED, _DONE]


@pytest.mark.django_db(transaction=True)
def test_mail_that_lands_in_the_resumed_run_is_read_with_the_rest_in_one_further_run() -> None:
    async def asks() -> Any:
        await planner.tell(InboundKind.ANSWER, "blue")
        await planner.tell(InboundKind.REPORT, "the report")
        return _calls("ask")

    async def hears() -> str:
        await planner.tell(InboundKind.STEER, "hurry")
        return "resumed"

    planner = _Planner(asks, hears)

    planner.work()

    assert planner.unread() == []
    assert [planner.read.count(text) for text in ("blue", "the report", "hurry")] == [1, 1, 1]
    assert planner.runs.ended == [_PARKED, _DONE, _DONE]


@pytest.mark.django_db(transaction=True)
def test_the_rest_is_read_when_the_resumed_run_ends_past_the_jobs_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Each run spends 40 of its own 60 seconds, so only the job's 60 have passed.
    async def spends_most_of_its_limit() -> None:
        move_the_clock_on(monkeypatch, 40)
        await asyncio.sleep(0.01)

    async def asks() -> Any:
        await planner.tell(InboundKind.ANSWER, "blue")
        await planner.tell(InboundKind.REPORT, "the report")
        await spends_most_of_its_limit()
        return _calls("ask")

    async def goes_on() -> str:
        await spends_most_of_its_limit()
        return "resumed"

    planner = _Planner(asks, goes_on)

    planner.work(timeout=60)

    assert planner.unread() == []
    assert planner.runs.ended == [_PARKED, _DONE, _DONE]


@pytest.mark.django_db(transaction=True)
def test_a_thread_that_asks_again_with_an_answer_waiting_still_reads_its_report() -> None:
    async def asks() -> Any:
        for kind, text in (("answer", "blue"), ("answer", "green"), ("report", "the report")):
            await planner.tell(InboundKind(kind), text)
        return _calls("ask")

    async def asks_again() -> Any:
        return _calls("ask")

    planner = _Planner(asks, asks_again)

    planner.work()

    assert planner.unread() == []
    assert [planner.read.count(text) for text in ("blue", "green", "the report")] == [1, 1, 1]
    assert planner.runs.ended == [_PARKED, _PARKED, _DONE, _DONE]


@pytest.mark.django_db(transaction=True)
def test_a_thread_answered_each_time_it_asks_ends_with_the_jobs_timeout(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = JobClock(monkeypatch)

    async def asks() -> Any:
        if len(planner.runs.ended) == 3:
            clock.skip(60)
        await planner.tell(InboundKind.ANSWER, "blue")
        return _calls("ask")

    planner = _Planner(*[asks] * 8)  # not endless, so that a job with no limit fails, not hangs

    assert planner.work(timeout=60) is _PARKED

    assert planner.runs.ended == [_PARKED] * 4
    assert "has run for its timeout=" in caplog.text
    assert planner.unread() == ["blue"]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("unlinked", [True, False])
def test_a_child_that_lost_its_limits_in_the_resumed_run_is_not_woken_for_the_rest(
    unlinked: bool,
) -> None:
    async def asks() -> Any:
        await planner.tell(InboundKind.ANSWER, "blue")
        await planner.tell(InboundKind.REPORT, "the report")
        return _calls("ask")

    async def loses_them() -> str:
        if unlinked:
            await planner.store.unlink_parent(_HERE.thread_id, request=planner.request)
        return "resumed"

    planner = _Planner(asks, loses_them)
    parent = ThreadRef("t-parent", "planner")
    lineage = ChildLineageRecord(root=parent, depth=1, tools=["ask"], gated=[])

    planner.work(parent=parent, lineage=lineage)

    assert planner.unread() == (["the report"] if unlinked else [])
    assert planner.runs.ended == [_PARKED, _DONE] + ([] if unlinked else [_DONE])


@pytest.mark.django_db(transaction=True)
def test_a_resumed_run_that_fails_does_not_wake_its_thread_for_the_rest() -> None:
    async def asks() -> Any:
        await planner.tell(InboundKind.ANSWER, "blue")
        await planner.tell(InboundKind.REPORT, "the report")
        return _calls("ask")

    async def fails() -> Any:
        raise ValueError("the model is down")

    planner = _Planner(asks, fails)

    planner.work()

    assert planner.unread() == ["the report"]
    assert planner.runs.ended == [_PARKED, RunOutcome.ERROR]


@pytest.mark.django_db(transaction=True)
def test_a_run_started_on_the_runner_during_a_resume_still_wakes_its_own_thread() -> None:
    other = ThreadRef("t-other", "planner")

    async def asks() -> Any:
        await planner.tell(InboundKind.ANSWER, "blue")
        return _calls("ask")

    async def starts_another() -> str:
        await runner.run_to_first_stop(
            "planner", "go", planner.user, timeout=5, thread_id=other.thread_id
        )
        return "resumed"

    async def asks_elsewhere() -> Any:
        await planner.queue.enqueue(
            other, InboundKind.ANSWER, {"text": "green"}, request=planner.request
        )
        return _calls("ask")

    planner = _Planner(asks, starts_another, asks_elsewhere)
    runner = AGUIHeadlessRunner(planner.server)

    async_to_sync(runner.run_to_first_stop)(
        "planner", "go", planner.user, timeout=5, thread_id=_HERE.thread_id
    )

    assert async_to_sync(planner.queue.pending)(other, request=planner.request) == []
    assert planner.read.count("green") == 1
