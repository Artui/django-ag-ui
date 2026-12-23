from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import anyio
import pytest
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.persistence.types.run_end_reason import RunEndReason
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus
from pydantic_ai import Agent
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai_harness.sub_agents import SubAgent, SubAgents

from django_ag_ui import SubAgentObserver
from django_ag_ui.agent import run_owner as run_owner_module
from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.agent.heartbeat_stream import heartbeat_stream
from django_ag_ui.agent.utils import discard_tasks, pump_in_lockstep
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.agent.test_events_view import _body, _drain, _events, _factory, _route, _server
from tests.agent.test_subagent_task_control import _call
from tests.agent.test_task_controls_view import _model, _said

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
async def test_a_cancel_the_save_lets_escape_still_ends_the_run_as_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    save, saves = DefaultConversationStore.save, []

    async def cancelled_once(*args: Any, **kwargs: Any) -> None:
        saves.append(args)
        if len(saves) == 1:
            raise asyncio.CancelledError
        await save(*args, **kwargs)

    monkeypatch.setattr(DefaultConversationStore, "save", cancelled_once)

    events = await _ended(await _post(_server(_model(_said("done")))))

    assert [e["type"] for e in events if e["type"].startswith("RUN_")] == [
        "RUN_STARTED",
        "RUN_ERROR",
    ]


class _CancellingLog(DefaultRunStore):
    """A run store whose log write awaits something that was cancelled."""

    async def append(self, run_id: str, events: Any, *, request: Any) -> int | None:
        if any(event["type"] == "TOOL_CALL_START" for event in events):
            raise asyncio.CancelledError
        return await super().append(run_id, events, request=request)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("heartbeat", [0, 0.02])
async def test_a_cancel_the_run_store_lets_escape_fails_the_run_and_its_stream(
    heartbeat: float,
) -> None:
    tool, run_store = _Blocked(), _CancellingLog()
    config = build_ag_ui_config(heartbeat_seconds=heartbeat)
    body = await _post(_calling(tool.wait, run_store, config=config))

    done, _ = await asyncio.wait({body}, timeout=4)

    assert done, "the stream was left open"
    assert await _freed(run_store) == (ThreadRunStatus.FAILED, RunEndReason.ERROR)
    assert isinstance(body.exception(), RuntimeError)


@pytest.mark.django_db(transaction=True)
async def test_the_thread_takes_a_next_run_after_an_escaped_cancel() -> None:
    server = _calling(_raises, DefaultRunStore())
    await _ended(await _post(server))

    request = _factory().post("/agent/", data=_body("r2"), content_type="application/json")
    events = _events(await _drain(await _route(server, "endpoint")(request)))

    assert events[-1]["type"] == "RUN_FINISHED"


@pytest.mark.django_db(transaction=True)
async def test_a_cancel_a_delegates_tool_lets_escape_closes_the_delegation_first() -> None:
    child = Agent(_model(_said(_call("lookup", {}, "k1"))), name="kid", toolsets=[_tools(_raises)])
    delegate = _call("delegate_task", {"agent_name": "kid", "task": "Go."}, "c1")
    observer = SubAgentObserver(SubAgents(agents=[SubAgent(child)], agent_folders=None))
    server = _server(_model(_said(delegate), _said("done")), capabilities=[observer])

    events = await _ended(await _post(server))

    lifecycle = [e["type"] for e in events if e["type"].startswith(("SUBAGENT_", "RUN_"))]
    assert lifecycle == ["RUN_STARTED", "SUBAGENT_STARTED", "SUBAGENT_ERROR", "RUN_ERROR"]
    assert _results(events) == [("c1", "failed", _FAILED)]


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
async def test_the_run_timeout_still_ends_the_run_timed_out() -> None:
    tool, run_store, audit = _Blocked(), DefaultRunStore(), _Audit()
    config = build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=0.2)
    server = _calling(tool.wait, run_store, config=config, audit_logger=audit)

    events = await _ended(await _post(server))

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
