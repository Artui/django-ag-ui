from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser
from django_spec_agents.child_sessions.drain_inbound import DrainInbound
from django_spec_agents.child_sessions.types.inbound_kind import InboundKind
from django_spec_agents.child_sessions.waking_inbound_queue import WakingInboundQueue
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_inbound_queue import DefaultInboundQueue
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus
from pydantic_ai import CallDeferred
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from django_ag_ui import AGUIServer, ToolRegistry, tool
from django_ag_ui.agent import agui_server
from django_ag_ui.agent.agui_headless_runner import AGUIHeadlessRunner
from django_ag_ui.agent.django_agui_view import DjangoAGUIView
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.agent.worker_queue import WorkerQueue
from tests.authed_request_factory import AuthedAsyncRequestFactory, AuthedRequestFactory

_THREAD = ThreadRef("t-page", "planner")
_CHILD = ThreadRef("t-child", "helper")
_REPORT = {"text": "<task_output>42 rows</task_output>", "output": "42 rows", "outcome": "ok"}


class _ReportsBeforeTheEnd(DefaultRunStore):
    """Queues one message as the next run's end is about to be recorded, past its last read."""

    queue: Any = None
    kind = InboundKind.REPORT
    away = False

    async def append(self, run_id: str, events: Any, **kwargs: Any) -> int | None:
        if self.away and any(event["type"] == "TEXT_MESSAGE_START" for event in events):
            raise RuntimeError("the database went away")
        return await super().append(run_id, events, **kwargs)

    async def finish(self, thread_id: str, run_id: str, outcome: Any, **kwargs: Any) -> Any:
        queue, self.queue = self.queue, None
        if queue is not None:
            await _mail(queue, kwargs["request"], self.kind)
        return await super().finish(thread_id, run_id, outcome, **kwargs)


class _Mount:
    """A mount whose model answers with the report it was told, over one inbound queue."""

    def __init__(self, inbox: Any = None, *, waking: bool = True, late: bool = True) -> None:
        self.sent: list[str] = []
        self.fails = self.asks = False
        self.hold: asyncio.Event | None = None
        self.inbox = DefaultInboundQueue() if inbox is None else inbox
        self.runs = _ReportsBeforeTheEnd()
        self.queue: Any = self.inbox
        if waking:
            self.queue = WakingInboundQueue(self.inbox, runner=None, runs=self.runs, timeout=5)
        self.worker: WorkerQueue | None = None
        registry = ToolRegistry()

        @tool(registry)
        def ask(topic: str) -> str:
            """Ask the person a question."""
            raise CallDeferred(kind="question")

        self.options: dict[str, Any] = {
            "model": FunctionModel(stream_function=self._answer),
            "csrf_exempt": True,
            "conversation_store": DefaultConversationStore(),
            "step_store": DefaultStepStore,
            "run_store": self.runs,
            "capabilities": [DrainInbound(self.queue, "planner")],
            "config": build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=120),
            "id": "planner",
            "inbound_queue": self.queue,
        }
        self.server = AGUIServer(registry, **self.options)
        self.queued = AGUIServer(registry, firing_queue=self, **self.options)
        self.runner = AGUIHeadlessRunner(self.server)
        if waking:
            self.queue.runner = self.runner
        if late:
            self.runs.queue = self.queue

    async def _answer(self, messages: list, info: AgentInfo) -> Any:
        self.sent.append(str(messages[-1]))
        if self.fails:
            raise RuntimeError("the model is down")
        if self.asks and len(self.sent) == 1:
            yield {0: DeltaToolCall(name="ask", json_args='{"topic": "x"}', tool_call_id="c1")}
            return
        yield "the child found 42 rows" if "42 rows" in self.sent[-1] else "started a child"
        if self.hold is not None and len(self.sent) == 1:
            await self.hold.wait()

    def enqueue(self, spec_name: str, params: Mapping[str, Any], *, actor: Any) -> str:
        self.worker = WorkerQueue(AGUIHeadlessRunner(self.queued))
        return self.worker.enqueue(spec_name, params, actor=actor)

    async def post(self, request: Any, *, route: str = "endpoint", **kwargs: Any) -> Any:
        return await next(p for p in self.server.urls[0] if p.name == route).callback(
            request, **kwargs
        )

    async def turn(self, request: Any = None, **kwargs: Any) -> str:
        response = await self.post(_post() if request is None else request, **kwargs)
        return "".join([chunk.decode() async for chunk in response.streaming_content])

    async def pending(self) -> int:
        return len(await self.inbox.pending(_THREAD, request=_post()))

    async def status(self) -> ThreadRunStatus:
        state = await self.runs.get("t-page", request=_post())
        assert state is not None
        return state.status


def _post(run_id: str = "r-page", *, detach: bool = False, factory: Any = None) -> Any:
    body = {
        "threadId": "t-page",
        "runId": run_id,
        "state": {},
        "messages": [{"id": f"u-{run_id}", "role": "user", "content": "go"}],
        "tools": [],
        "context": [],
        "forwardedProps": {"detach": detach},
    }
    return (factory or AuthedAsyncRequestFactory()).post(
        "/agent/", data=json.dumps(body), content_type="application/json"
    )


async def _mail(queue: Any, request: Any, kind: InboundKind = InboundKind.REPORT) -> None:
    await queue.enqueue(_THREAD, kind, _REPORT, request=request, sender=_CHILD)


async def _quiet() -> None:
    """Wait for every task the turn left behind; a thread that wakes for ever times out."""
    async with asyncio.timeout(10):
        while others := asyncio.all_tasks() - {asyncio.current_task()}:
            await asyncio.wait(others)


@pytest.mark.django_db(transaction=True)
async def test_a_report_that_lands_after_a_page_runs_last_read_wakes_its_thread() -> None:
    mount = _Mount()

    page = await mount.turn()
    await _quiet()

    assert "started a child" in page
    assert len(mount.sent) == 2
    assert "42 rows" in mount.sent[1]
    assert await mount.pending() == 0
    stored = await DefaultConversationStore().load("t-page", request=_post())
    assert stored is not None
    assert "the child found 42 rows" in str(stored.messages[-1])
    assert await mount.status() is ThreadRunStatus.IDLE


@pytest.mark.django_db(transaction=True)
async def test_a_page_run_resuming_another_wakes_its_thread() -> None:
    mount = _Mount(late=False)
    await mount.turn()
    mount.runs.queue = mount.queue

    await mount.turn(_post("r-again"), route="resume", resume_from="r-page")
    await _quiet()

    assert len(mount.sent) == 3
    assert "42 rows" in mount.sent[2]
    assert await mount.pending() == 0


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("detach", [True, False])
async def test_a_page_run_whose_client_left_wakes_its_thread(detach: bool) -> None:
    mount = _Mount()
    mount.hold = asyncio.Event()
    page = asyncio.ensure_future(mount.turn(_post(detach=detach)))
    while not mount.sent:
        await asyncio.sleep(0.01)

    page.cancel()
    await asyncio.wait([page])
    if detach:
        mount.hold.set()
    await _quiet()

    assert page.cancelled()
    log = await mount.runs.read("r-page", request=_post())
    assert (log[-1].event["type"] == "RUN_FINISHED") is detach
    assert len(mount.sent) == 2
    assert "42 rows" in mount.sent[1]
    assert await mount.pending() == 0


@pytest.mark.django_db(transaction=True)
async def test_mail_older_than_a_page_run_does_not_wake_its_thread() -> None:
    mount = _Mount(late=False)
    # A mount that never reads its inbox, so the message is still there when the run ends.
    unread = {**mount.options, "capabilities": []}
    mount.server = AGUIServer(ToolRegistry(), **unread)
    mount.queue.runner = AGUIHeadlessRunner(mount.server)
    await _mail(mount.inbox, _post())

    await mount.turn()
    await _quiet()

    assert len(mount.sent) == 1
    assert await mount.pending() == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("failing", ["model", "run store"])
async def test_a_page_run_that_ends_in_an_error_does_not_wake_its_thread(failing: str) -> None:
    mount = _Mount()
    mount.fails, mount.runs.away = failing == "model", failing == "run store"

    page = await mount.turn()
    await _quiet()

    assert page.count("RUN_ERROR") == 1
    assert len(mount.sent) == 1
    assert await mount.pending() == 1


@pytest.mark.django_db(transaction=True)
async def test_a_page_run_on_a_queue_that_does_not_wake_leaves_its_mail_unread(
    caplog: pytest.LogCaptureFixture,
) -> None:
    mount = _Mount(waking=False)

    page = await mount.turn()
    await _quiet()

    assert "RUN_FINISHED" in page
    assert len(mount.sent) == 1
    assert await mount.pending() == 1
    assert caplog.records == []


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("kind", "requests", "status"),
    [
        (InboundKind.REPORT, 1, ThreadRunStatus.WAITING),
        (InboundKind.ANSWER, 2, ThreadRunStatus.IDLE),
    ],
)
async def test_a_page_run_that_parks_is_woken_only_by_its_answer(
    kind: InboundKind, requests: int, status: ThreadRunStatus
) -> None:
    mount = _Mount()
    mount.asks = True
    mount.runs.kind = kind

    await mount.turn()
    await _quiet()

    assert len(mount.sent) == requests
    assert await mount.status() is status


@pytest.mark.django_db(transaction=True)
async def test_a_queued_browser_start_is_woken_once_by_its_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mount = _Mount()
    mount.server = mount.queued
    wakes: list[ThreadRef] = []
    wake_thread = agui_server.wake_thread

    async def counted(thread: ThreadRef, **kwargs: Any) -> Any:
        wakes.append(thread)
        return await wake_thread(thread, **kwargs)

    monkeypatch.setattr(agui_server, "wake_thread", counted)
    response = await mount.post(_post(detach=True))
    assert json.loads(response.content) == {"thread_id": "t-page", "run_id": "r-page"}
    assert mount.worker is not None

    await mount.worker.work()
    await _quiet()

    assert wakes == [_THREAD]
    assert len(mount.sent) == 2
    assert await mount.pending() == 0


class _Runner:
    """A runner whose start waits for ``release``, then fails."""

    def __init__(self) -> None:
        self.release = asyncio.Event()
        self.timeouts: list[float] = []

    async def start(self, *args: Any, timeout: float, **kwargs: Any) -> Any:
        self.timeouts.append(timeout)
        await self.release.wait()
        raise RuntimeError("no worker is up")


@pytest.mark.django_db(transaction=True)
async def test_a_wake_neither_holds_up_nor_breaks_the_pages_stream(
    caplog: pytest.LogCaptureFixture,
) -> None:
    mount, runner = _Mount(), _Runner()
    mount.queue.runner = runner

    page = await asyncio.wait_for(mount.turn(), timeout=5)
    assert "RUN_FINISHED" in page
    assert "acting on a run's end" not in caplog.text
    runner.release.set()
    await _quiet()

    assert runner.timeouts == [mount.queue.timeout]
    assert "acting on a run's end" in caplog.text
    assert await mount.status() is ThreadRunStatus.IDLE
    assert await mount.pending() == 1


class _Unreadable(DefaultInboundQueue):
    """An inbox whose ``pending`` fails, counting the reads."""

    reads = 0

    async def pending(self, *args: Any, **kwargs: Any) -> Any:
        self.reads += 1
        raise RuntimeError("the inbox is down")


@pytest.mark.django_db(transaction=True)
async def test_a_page_run_whose_inbox_cannot_be_read_is_served_with_no_wake(
    caplog: pytest.LogCaptureFixture,
) -> None:
    mount = _Mount(_Unreadable(), late=False)

    page = await mount.turn()
    await _quiet()

    assert "RUN_FINISHED" in page
    assert "could not read the inbox of thread t-page" in caplog.text
    assert mount.inbox.reads == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.filterwarnings("ignore:django-ag-ui:RuntimeWarning")
@pytest.mark.parametrize("served", ["anonymous", "wsgi"])
async def test_a_page_run_nothing_could_wake_after_does_not_read_its_inbox(served: str) -> None:
    mount = _Mount(_Unreadable(), late=False)
    if served == "anonymous":
        request = _post()
        request.user = AnonymousUser()
        open_to_all = {**mount.options, "require_authenticated": False}
        mount.server = AGUIServer(ToolRegistry(), **open_to_all)
    else:
        request = _post(factory=AuthedRequestFactory())

    page = await mount.turn(request)
    await _quiet()

    assert "RUN_FINISHED" in page
    assert mount.inbox.reads == 0


@pytest.mark.django_db(transaction=True)
async def test_a_view_mounted_without_a_server_wakes_nothing_and_logs_nothing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    mount = _Mount()
    options = {**mount.options, "agent_id": mount.options["id"]}
    del options["id"]

    response = await DjangoAGUIView(ToolRegistry(), **options)(_post())
    page = "".join([chunk.decode() async for chunk in response.streaming_content])
    await _quiet()

    assert "RUN_FINISHED" in page
    assert caplog.records == []
    assert await mount.pending() == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("deleted", [False, True])
async def test_a_child_deleted_during_its_page_run_is_not_woken_without_its_limits(
    deleted: bool,
) -> None:
    mount, request = _Mount(), _post()
    lineage = ChildLineageRecord(root=_CHILD, depth=1, tools=[])
    child = Conversation("t-page", messages=[], owner_id="1", parent=_CHILD, lineage=lineage)
    await DefaultConversationStore().save(child, request=request)
    mount.hold = asyncio.Event()
    page = asyncio.ensure_future(mount.turn())
    while not mount.sent:
        await asyncio.sleep(0.01)

    if deleted:
        await mount.server.delete_conversation("t-page", request=request)
    mount.hold.set()
    await page
    await _quiet()

    assert len(mount.sent) == (1 if deleted else 2)
    assert await mount.pending() == (1 if deleted else 0)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("deleted", [False, True])
@pytest.mark.parametrize("entry", ["start", "run_to_first_stop"])
async def test_a_new_child_deleted_during_its_first_run_is_not_woken_without_its_limits(
    entry: str, deleted: bool
) -> None:
    mount, request = _Mount(), _post()
    mount.hold = asyncio.Event()
    lineage = ChildLineageRecord(root=_CHILD, depth=1, tools=[])
    run = getattr(mount.runner, entry)(
        "planner",
        "go",
        request.user,
        timeout=5,
        thread_id="t-page",
        parent=_CHILD,
        lineage=lineage,
    )
    running = asyncio.ensure_future(run)
    while not mount.sent:
        await asyncio.sleep(0.01)

    if deleted:
        await mount.server.delete_conversation("t-page", request=request)
    mount.hold.set()
    await running
    await _quiet()

    assert len(mount.sent) == (1 if deleted else 2)
    assert await mount.pending() == (1 if deleted else 0)
