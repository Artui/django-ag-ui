from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import anyio
import pytest
from django_spec_agents import ToolFailureConfig
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.persistence.types.run_end_reason import RunEndReason
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus
from pydantic_ai import Agent, DeferredToolRequests
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai_harness.sub_agents import SubAgent, SubAgents, TaskControl

from django_ag_ui import SUBAGENT_EVENT_NAME, SubAgentObserver
from django_ag_ui.agent import run_owner as run_owner_module
from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.agent.heartbeat_stream import heartbeat_stream
from django_ag_ui.agent.utils import discard_tasks, pump_in_lockstep
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.agent.is_start_save import is_start_save
from tests.agent.test_events_view import _body, _drain, _events, _factory, _route, _server
from tests.agent.test_subagent_task_control import _call
from tests.agent.test_task_controls_view import _model, _said
from tests.mentions.test_a_hanging_resolve import _LIMIT, _pass_the_run_limit

_Tool = Callable[[], Awaitable[str]]


async def _raises() -> str:
    raise asyncio.CancelledError


def _cancelled_soon() -> asyncio.Future[None]:
    job = asyncio.ensure_future(asyncio.sleep(60))
    asyncio.get_running_loop().call_later(0.05, job.cancel)
    return job


async def _awaits_a_cancelled_task() -> str:
    await _cancelled_soon()
    return "never"


async def _awaits_it_shielded_in_a_task_group() -> str:
    async with anyio.create_task_group():
        await asyncio.shield(_cancelled_soon())
    return "never"


_FAILED = "Tool execution was interrupted by an error."
_INTERRUPTED = "The tool call was interrupted before a result was produced."
_ESCAPES = [_raises, _awaits_a_cancelled_task, _awaits_it_shielded_in_a_task_group]


class _Audit:
    def __init__(self) -> None:
        self.errors: list[str | None] = []

    def record(self, event: Any) -> None:
        if event.tool_name == "agent.run":
            self.errors.append(event.error)


class _Blocked:
    """A tool that waits for ever, and says when it began and that it was cancelled."""

    def __init__(self) -> None:
        self.began, self.cancelled = asyncio.Event(), asyncio.Event()

    async def wait(self) -> str:
        self.began.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cancelled.set()
            raise
        return "never"


def _tools(tool: _Tool) -> FunctionToolset[Any]:
    toolset: FunctionToolset[Any] = FunctionToolset()
    toolset.add_function(tool, name="lookup", description="Look up.", takes_ctx=False)
    return toolset


def _calling(tool: _Tool, run_store: DefaultRunStore | None, **server: Any) -> AGUIServer:
    model = _model(_said(_call("lookup", {}, "c1")), _said("done"))
    return _server(model, run_store, toolsets=[_tools(tool)], **server)


async def _post(server: AGUIServer, *, detach: bool = True) -> asyncio.Future[str]:
    """The run's body, read in a task of its own as a server reads it."""
    body = {**json.loads(_body("r1")), "forwardedProps": {"detach": detach}}
    request = _factory().post("/agent/", data=json.dumps(body), content_type="application/json")
    return asyncio.ensure_future(_drain(await _route(server, "endpoint")(request)))


async def _ended(body: asyncio.Future[str]) -> list[dict[str, Any]]:
    done, _ = await asyncio.wait({body}, timeout=4)
    assert done, "the stream was left open"
    return _events(body.result())


def _results(events: list[dict[str, Any]]) -> list[tuple[str, str | None, str]]:
    results = [e for e in events if e["type"] == "TOOL_CALL_RESULT"]
    return [(e["toolCallId"], e.get("outcome"), e["content"]) for e in results]


async def _freed(run_store: DefaultRunStore) -> tuple[ThreadRunStatus, RunEndReason | None]:
    state = await run_store.get("t1", request=_factory().get("/"))
    assert state is not None
    assert state.active_run_id is None
    return state.status, state.reason


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("heartbeat", [0, 0.02])
@pytest.mark.parametrize("stored", [True, False])
@pytest.mark.parametrize("tool", _ESCAPES)
async def test_a_cancel_a_tool_lets_escape_ends_the_run_as_an_error(
    tool: _Tool, stored: bool, heartbeat: float
) -> None:
    run_store, audit = DefaultRunStore() if stored else None, _Audit()
    config = build_ag_ui_config(heartbeat_seconds=heartbeat, run_timeout_seconds=300)
    server = _calling(tool, run_store, config=config, audit_logger=audit)

    events = await _ended(await _post(server))

    assert [e["code"] for e in events if e["type"] == "RUN_ERROR"] == ["error"]
    assert events[-1]["type"] == "RUN_ERROR"
    assert "timestamp" in events[-1]
    assert audit.errors == [
        "run failed: a CancelledError escaped, and nobody had cancelled the run"
    ]
    if run_store is not None:
        assert await _freed(run_store) == (ThreadRunStatus.FAILED, RunEndReason.ERROR)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("tool", _ESCAPES)
async def test_the_interrupted_call_gets_a_failed_result_before_the_run_error(tool: _Tool) -> None:
    events = await _ended(await _post(_calling(tool, None)))

    assert _results(events) == [("c1", "failed", _FAILED)]
    ends = ("TOOL_CALL_END", "TOOL_CALL_RESULT", "RUN_ERROR")
    assert [e["type"] for e in events if e["type"] in ends] == list(ends)


@pytest.mark.django_db(transaction=True)
async def test_only_the_calls_an_escaped_cancel_interrupts_get_a_failed_result() -> None:
    answered = asyncio.Event()

    async def quick() -> str:
        answered.set()
        return "found"

    async def escapes() -> str:
        await answered.wait()
        await asyncio.sleep(0.05)
        raise asyncio.CancelledError

    toolset = FunctionToolset([quick, escapes])
    calls = {0: _call("quick", {}, "c1")[0], 1: _call("escapes", {}, "c2")[0]}
    model = _model(_said(calls), _said("done"))

    events = await _ended(await _post(_server(model, toolsets=[toolset])))

    assert _results(events) == [("c1", None, "found"), ("c2", "failed", _FAILED)]
    assert events[-1]["type"] == "RUN_ERROR"


@pytest.mark.django_db(transaction=True)
async def test_a_cancel_the_save_at_the_end_lets_escape_still_ends_the_run_as_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    save, saves = DefaultConversationStore.save, []

    async def cancelled_once(self: Any, conversation: Any, *, request: Any) -> None:
        if not is_start_save(conversation):
            saves.append(conversation)
            if len(saves) == 1:
                raise asyncio.CancelledError
        await save(self, conversation, request=request)

    monkeypatch.setattr(DefaultConversationStore, "save", cancelled_once)

    events = await _ended(await _post(_server(_model(_said("done")))))

    assert [e["type"] for e in events if e["type"].startswith("RUN_")] == [
        "RUN_STARTED",
        "RUN_ERROR",
    ]


class _FailingLog(DefaultRunStore):
    """A run store whose log write of an event of one type raises."""

    def __init__(self, error: BaseException, event: str = "TOOL_CALL_START") -> None:
        super().__init__()
        self._error, self._event = error, event

    async def append(self, run_id: str, events: Any, *, request: Any) -> int | None:
        if any(event["type"] == self._event for event in events):
            raise self._error
        return await super().append(run_id, events, request=request)


_WITHHELD = "The run failed. The failure has been recorded."
_ESCAPED = "a CancelledError escaped, and nobody had cancelled the run"
_AWAY = "the database went away"


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("heartbeat", [0, 0.02])
@pytest.mark.parametrize("detail", [False, True])
@pytest.mark.parametrize(
    ("error", "said"),
    [(RuntimeError(_AWAY), _AWAY), (asyncio.CancelledError(), _ESCAPED)],
    ids=["error", "escaped cancel"],
)
async def test_a_run_store_that_fails_mid_run_ends_the_stream_with_one_run_error(
    error: BaseException, said: str, detail: bool, heartbeat: float
) -> None:
    tool, run_store, audit = _Blocked(), _FailingLog(error), _Audit()
    failure = ToolFailureConfig(include_detail=detail)
    config = build_ag_ui_config(heartbeat_seconds=heartbeat, tool_failure=failure)
    server = _calling(tool.wait, run_store, config=config, audit_logger=audit)

    events = await _ended(await _post(server))

    ends = [(e["message"], e["code"]) for e in events if e["type"] == "RUN_ERROR"]
    assert ends == [(said if detail else _WITHHELD, "error")]
    assert events[-1]["type"] == "RUN_ERROR"
    assert "timestamp" in events[-1]
    assert await _freed(run_store) == (ThreadRunStatus.FAILED, RunEndReason.ERROR)
    assert audit.errors == [f"run failed: {said}"]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("end", ["RUN_FINISHED", "RUN_ERROR"])
async def test_a_run_store_that_fails_on_a_runs_end_adds_no_second_end(
    end: str, caplog: pytest.LogCaptureFixture
) -> None:
    async def finds() -> str:
        return "found"

    run_store = _FailingLog(RuntimeError(_AWAY), end)
    tool = finds if end == "RUN_FINISHED" else _raises

    events = await _ended(await _post(_calling(tool, run_store)))

    ends = [e["type"] for e in events if e["type"] in ("RUN_FINISHED", "RUN_ERROR")]
    assert ends == [end] == [events[-1]["type"]]
    logged = [record.exc_info[1] for record in caplog.records if record.exc_info]
    assert [str(error) for error in logged] == [_AWAY]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("log_fails", [True, False], ids=["both stores", "conversations only"])
async def test_a_failed_run_whose_save_fails_too_still_ends_and_is_audited_once(
    log_fails: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def away(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("no conversations either")

    monkeypatch.setattr(DefaultConversationStore, "save", away)
    run_store = _FailingLog(RuntimeError(_AWAY)) if log_fails else DefaultRunStore()
    audit = _Audit()

    events = await _ended(await _post(_calling(_raises, run_store, audit_logger=audit)))

    assert [e["message"] for e in events if e["type"] == "RUN_ERROR"] == [_WITHHELD]
    assert events[-1]["type"] == "RUN_ERROR"
    assert audit.errors == [f"run failed: {_AWAY if log_fails else _ESCAPED}"]


@pytest.mark.django_db(transaction=True)
async def test_a_failed_run_whose_first_save_at_its_end_fails_is_audited_once_and_saved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    saves, save = [RuntimeError("no conversations yet")], DefaultConversationStore.save

    async def away_once(self: Any, conversation: Any, *, request: Any) -> None:
        if saves and not is_start_save(conversation):
            raise saves.pop()
        await save(self, conversation, request=request)

    monkeypatch.setattr(DefaultConversationStore, "save", away_once)
    audit = _Audit()

    events = await _ended(await _post(_calling(_raises, DefaultRunStore(), audit_logger=audit)))

    assert [e["message"] for e in events if e["type"] == "RUN_ERROR"] == [_WITHHELD]
    assert audit.errors == [f"run failed: {_ESCAPED}"]
    assert saves == []
    request = _factory().get("/")
    assert await DefaultConversationStore().load("t1", request=request) is not None


@pytest.mark.django_db(transaction=True)
async def test_a_client_that_leaves_while_a_failed_run_is_saved_still_frees_the_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    saving, save = _Blocked(), DefaultConversationStore.save

    async def held_at_the_end(self: Any, conversation: Any, *, request: Any) -> None:
        if is_start_save(conversation):
            await save(self, conversation, request=request)
            return
        await saving.wait()

    monkeypatch.setattr(DefaultConversationStore, "save", held_at_the_end)
    run_store, audit = _FailingLog(RuntimeError(_AWAY)), _Audit()
    body = await _post(_calling(_Blocked().wait, run_store, audit_logger=audit), detach=False)
    await asyncio.wait_for(saving.began.wait(), 4)

    body.cancel()
    await _all_settled()

    assert await _freed(run_store) == (ThreadRunStatus.FAILED, RunEndReason.ERROR)
    assert audit.errors == [f"run failed: {_AWAY}"]


class _HeldFinish:
    """Holds every write of a run's end until released, and notes the outcomes written."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.began, self.release = asyncio.Event(), asyncio.Event()
        self.written: list[RunOutcome] = []
        finish = DefaultRunStore.finish

        async def held(store: Any, thread: str, run: str, outcome: Any, **kwargs: Any) -> bool:
            self.began.set()
            await self.release.wait()
            self.written.append(outcome)
            return await finish(store, thread, run, outcome, **kwargs)

        monkeypatch.setattr(DefaultRunStore, "finish", held)


async def _all_settled() -> None:
    async with asyncio.timeout(4):
        while others := asyncio.all_tasks() - {asyncio.current_task()}:
            await asyncio.wait(others)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("cancels", [1, 2])
@pytest.mark.parametrize("detach", [False, True])
@pytest.mark.parametrize(
    ("fails", "outcome", "end"),
    [
        (True, RunOutcome.ERROR, (ThreadRunStatus.FAILED, RunEndReason.ERROR)),
        (False, RunOutcome.COMPLETED, (ThreadRunStatus.IDLE, None)),
    ],
    ids=["failed", "completed"],
)
async def test_a_client_that_leaves_while_a_runs_end_is_recorded_does_not_undo_it(
    fails: bool,
    outcome: RunOutcome,
    end: Any,
    detach: bool,
    cancels: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def finds() -> str:
        return "found"

    held = _HeldFinish(monkeypatch)
    run_store = _FailingLog(RuntimeError(_AWAY)) if fails else DefaultRunStore()
    body = await _post(_calling(finds, run_store), detach=detach)
    await asyncio.wait_for(held.began.wait(), 4)

    for _ in range(cancels):
        body.cancel()
        await asyncio.sleep(0.02)
    held.release.set()
    await _all_settled()

    assert await _freed(run_store) == end
    assert held.written == [outcome]


@pytest.mark.django_db(transaction=True)
async def test_a_client_that_leaves_while_the_watcher_stops_still_frees_the_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(run_owner_module, "_WATCH_SECONDS", 0.01)
    renewing, stopping = asyncio.Event(), asyncio.Event()

    async def renew(*args: Any, **kwargs: Any) -> bool:
        renewing.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopping.set()
            await asyncio.Event().wait()
        return True

    async def fails_once_renewing() -> str:
        await renewing.wait()
        raise asyncio.CancelledError

    monkeypatch.setattr(DefaultRunStore, "renew", renew)
    run_store = DefaultRunStore()
    body = await _post(_calling(fails_once_renewing, run_store), detach=False)
    await asyncio.wait_for(stopping.wait(), 4)

    body.cancel()
    await _all_settled()

    assert await _freed(run_store) == (ThreadRunStatus.FAILED, RunEndReason.ERROR)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("leaves", [False, True])
async def test_a_run_store_that_never_records_the_end_does_not_hold_the_run(
    leaves: bool, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(run_owner_module, "_FINISH_SECONDS", 0.1)
    held = _HeldFinish(monkeypatch)
    body = await _post(_calling(_raises, DefaultRunStore()), detach=False)
    await asyncio.wait_for(held.began.wait(), 4)

    if leaves:
        body.cancel()
        await _all_settled()
    else:
        assert (await _ended(body))[-1]["type"] == "RUN_ERROR"
        await _all_settled()

    assert held.written == []
    assert "gave up recording how run r1 ended" in caplog.text


@pytest.mark.django_db(transaction=True)
async def test_a_delegates_call_that_waits_for_approval_stays_open() -> None:
    async def lookup() -> str:
        return "Found."

    toolset: FunctionToolset[Any] = FunctionToolset()
    toolset.add_function(lookup, takes_ctx=False, requires_approval=True)
    child = Agent(
        _model(_said(_call("lookup", {}, "k1"))),
        name="kid",
        toolsets=[toolset],
        output_type=[str, DeferredToolRequests],
    )
    delegate = _call("delegate_task", {"agent_name": "kid", "task": "Go."}, "c1")
    agents = [SubAgent(child)]
    sub_agents = SubAgents(agents=agents, agent_folders=None, forward_deferred_calls=True)
    server = _server(_model(_said(delegate)), capabilities=[SubAgentObserver(sub_agents)])

    events = await _ended(await _post(server))

    assert "k1" in [e.get("toolCallId") for e in events if e["type"] == "TOOL_CALL_START"]
    assert _results(events) == []
    assert events[-1]["outcome"]["type"] == "interrupt"


@pytest.mark.django_db(transaction=True)
async def test_the_thread_takes_a_next_run_after_an_escaped_cancel() -> None:
    server = _calling(_raises, DefaultRunStore())
    await _ended(await _post(server))

    request = _factory().post("/agent/", data=_body("r2"), content_type="application/json")
    events = _events(await _drain(await _route(server, "endpoint")(request)))

    assert events[-1]["type"] == "RUN_FINISHED"


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("error", [asyncio.CancelledError, ValueError])
@pytest.mark.parametrize("control", [None, TaskControl()], ids=["plain", "task-controlled"])
async def test_a_delegates_call_that_raises_is_answered_before_the_delegation_closes(
    control: TaskControl | None, error: type[BaseException]
) -> None:
    answered = asyncio.Event()

    async def _raises_second() -> str:
        await answered.wait()
        await asyncio.sleep(0.05)
        raise error

    async def answer() -> str:
        answered.set()
        return "Found."

    calls = {0: _call("answer", {}, "k0")[0], 1: _call("lookup", {}, "k1")[0]}
    toolsets = [_tools(_raises_second), FunctionToolset([answer])]
    child = Agent(_model(_said(calls)), name="kid", toolsets=toolsets)
    delegate = _call("delegate_task", {"agent_name": "kid", "task": "Go."}, "c1")
    sub_agents = SubAgents(agents=[SubAgent(child)], agent_folders=None, task_control=control)
    observer = SubAgentObserver(sub_agents)
    server = _server(_model(_said(delegate), _said("done")), capabilities=[observer])

    events = await _ended(await _post(server))

    said = ("SUBAGENT_", "RUN_", "TOOL_CALL_RESULT")
    assert [e["type"] for e in events if e["type"].startswith(said)] == [
        "RUN_STARTED",
        "SUBAGENT_STARTED",
        "TOOL_CALL_RESULT",
        "TOOL_CALL_RESULT",
        "SUBAGENT_ERROR",
        "TOOL_CALL_RESULT",
        "RUN_ERROR" if control is None and error is asyncio.CancelledError else "RUN_FINISHED",
    ]
    results = _results(events)
    assert results[:2] == [("k0", None, "Found."), ("k1", "failed", _FAILED)]
    assert [call for call, _, _ in results] == ["k0", "k1", "c1"]
    tagged = [e["toolCallId"] for e in events if e.get("subagentRunId") and "content" in e]
    assert tagged == ["k0", "k1"]
    steps = [e["value"] for e in events if e.get("name") == SUBAGENT_EVENT_NAME]
    settled = [step["tool"] for step in steps if step["phase"] == "tool_result"]
    assert [(tool["toolCallId"], tool["ok"]) for tool in settled] == [("k0", True), ("k1", False)]


@pytest.mark.django_db(transaction=True)
async def test_a_persons_cancel_still_ends_the_run_cancelled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(run_owner_module, "_WATCH_SECONDS", 0.05)
    tool, run_store, audit = _Blocked(), DefaultRunStore(), _Audit()
    server = _calling(tool.wait, run_store, audit_logger=audit)
    body = await _post(server)
    await asyncio.wait_for(tool.began.wait(), 4)

    cancel = _route(server, "thread_cancel")(_factory().post("/x/"), thread_id="t1")
    assert (await cancel).status_code == 202

    events = await _ended(body)
    assert events[-1]["type"] == "RUN_FINISHED"
    assert _results(events) == [("c1", "interrupted", _INTERRUPTED)]
    assert tool.cancelled.is_set()
    assert audit.errors == ["cancelled: run stopped"]
    assert await _freed(run_store) == (ThreadRunStatus.IDLE, None)


@pytest.mark.django_db(transaction=True)
async def test_a_disconnect_still_ends_the_run_cancelled() -> None:
    tool, run_store, audit = _Blocked(), DefaultRunStore(), _Audit()
    body = await _post(_calling(tool.wait, run_store, audit_logger=audit), detach=False)
    await asyncio.wait_for(tool.began.wait(), 4)

    await discard_tasks(body)

    assert body.cancelled()
    assert tool.cancelled.is_set()
    assert audit.errors == ["cancelled: client disconnected mid-run"]
    assert await _freed(run_store) == (ThreadRunStatus.IDLE, None)


@pytest.mark.django_db(transaction=True)
async def test_the_run_timeout_still_ends_the_run_timed_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tool, run_store, audit = _Blocked(), DefaultRunStore(), _Audit()
    config = build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=_LIMIT)
    server = _calling(tool.wait, run_store, config=config, audit_logger=audit)
    body = await _post(server)
    await asyncio.wait_for(tool.began.wait(), 10)

    _pass_the_run_limit(monkeypatch)
    events = await _ended(body)

    assert events[-1]["type"] == "RUN_FINISHED"
    assert _results(events) == [("c1", "interrupted", _INTERRUPTED)]
    assert audit.errors == ["cancelled: run timed out"]
    assert await _freed(run_store) == (ThreadRunStatus.IDLE, RunEndReason.TIMED_OUT)


async def _one_then_a_cancel() -> AsyncIterator[str]:
    yield "a"
    raise asyncio.CancelledError


async def test_the_pump_queues_an_escaped_cancel_behind_the_items_it_followed() -> None:
    out: asyncio.Queue[Any] = asyncio.Queue(maxsize=1)
    pump = asyncio.ensure_future(pump_in_lockstep(_one_then_a_cancel(), out))

    assert await out.get() == "a"
    out.task_done()
    escaped = await asyncio.wait_for(out.get(), 1)

    assert isinstance(escaped, RuntimeError)
    assert isinstance(escaped.__cause__, asyncio.CancelledError)
    await pump


async def test_a_pump_that_is_cancelled_queues_nothing_and_ends_cancelled() -> None:
    out: asyncio.Queue[Any] = asyncio.Queue(maxsize=1)
    pump = asyncio.ensure_future(pump_in_lockstep(_one_then_a_cancel(), out))
    while out.empty():
        await asyncio.sleep(0)

    pump.cancel()
    done, _ = await asyncio.wait({pump}, timeout=1)

    assert done, "the pump waited on a queue nobody reads"
    assert pump.cancelled()
    assert out.get_nowait() == "a"
    assert out.empty()


async def test_a_heartbeat_stream_raises_an_escaped_cancel_instead_of_beating_on() -> None:
    seen: list[str] = []

    async def read() -> None:
        async for chunk in heartbeat_stream(_one_then_a_cancel(), interval=0.02):
            seen.append(chunk)

    with pytest.raises(RuntimeError):
        await asyncio.wait_for(read(), 1)
    assert seen == ["a"]
