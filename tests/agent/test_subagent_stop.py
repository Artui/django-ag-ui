from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anyio
import pytest
from ag_ui.core import BaseEvent, SubagentStartedEvent
from django.urls import Resolver404, URLResolver
from django.urls.resolvers import RegexPattern
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from jsonschema import Draft202012Validator
from pydantic_ai import Agent
from pydantic_ai.exceptions import RunCancelled
from pydantic_ai.messages import (
    INTERRUPTED_TOOL_RETURN_CONTENT,
    ModelMessage,
    ModelRequest,
    ToolReturnPart,
)
from pydantic_ai.models.function import DeltaToolCall
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai_harness.sub_agents import (
    DelegationTasks,
    SubAgent,
    SubAgents,
    TaskControl,
    TaskStartedEvent,
)

from django_ag_ui import SUBAGENT_EVENT_NAME, SubAgentObserver
from django_ag_ui.agent import run_owner as run_owner_module
from django_ag_ui.agent.live_runs import LiveRuns
from django_ag_ui.agent.live_tasks import RUN_TASKS, LiveTasks
from django_ag_ui.agent.subagent_observer import SUBAGENT_SINK, SUBAGENT_TASKS
from django_ag_ui.agent.task_control_refused import TaskControlRefused
from django_ag_ui.agent.types.subagent_delegation import SubAgentDelegation
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.agent.test_events_view import _body, _drain, _events, _factory, _route, _server
from tests.agent.test_subagent_task_control import _call
from tests.agent.test_task_controls_view import Step, _model, _said
from tests.move_the_clock_on import move_the_clock_on

_SCHEMA = json.loads(
    (Path(__file__).parent.parent / "fixtures/contract/thread-runs.schema.json").read_text()
)
_WAIT = 10


def _words(agent: str) -> str:
    return (
        f"A person stopped the sub-agent '{agent}' before it finished; there is no result. "
        "Do not delegate this task again unless the person asks."
    )


class _Child:
    """A sub-agent held in its one tool until ``release``, and in its cleanup until ``clean``."""

    def __init__(self, name: str = "researcher", **options: Any) -> None:
        self.name = name
        self.entered, self.release = asyncio.Event(), asyncio.Event()
        self.stopping, self.clean, self.cleaned = asyncio.Event(), asyncio.Event(), False
        self.clean.set()
        self.agent: Agent[Any, Any] = Agent(
            _model(_said(_call("dig", {}, f"{name}-1")), _said(f"{name} found it.")),
            name=name,
            description="Digs.",
            toolsets=[FunctionToolset([self.dig])],
            **options,
        )

    async def dig(self) -> str:
        """Dig."""
        self.entered.set()
        try:
            await self.release.wait()
        except asyncio.CancelledError:
            self.stopping.set()
            await _within(self.clean.wait())
            self.cleaned = True
            raise
        return "Dug."


def _delegations(*agents: str, **extra: Any) -> Step:
    """One model response delegating to each of ``agents``, as ``call-1``, ``call-2``..."""
    return _said(
        {
            index: DeltaToolCall(
                name="delegate_task",
                json_args=json.dumps({"agent_name": agent, "task": "Go.", **extra}),
                tool_call_id=f"call-{index + 1}",
            )
            for index, agent in enumerate(agents)
        }
    )


class _Run:
    """One detached run on a real mount with a run store, whose parent records what it is told."""

    def __init__(
        self,
        *children: _Child,
        delegate: Step | None = None,
        control: TaskControl | None = None,
        then: tuple[Step, ...] = (),
        **server: Any,
    ) -> None:
        self.told: list[ModelMessage] = []
        self.next, self.hold = asyncio.Event(), asyncio.Event()
        self.hold.set()
        sub_agents = SubAgents(
            agents=[SubAgent(child.agent) for child in children],
            agent_folders=None,
            task_control=control,
        )
        self.server = _server(
            _model(delegate or _delegations(*(c.name for c in children)), *then, self._answer),
            DefaultRunStore(),
            capabilities=[SubAgentObserver(sub_agents)],
            **server,
        )
        self.sent: list[str] = []
        self.stream: asyncio.Future[None] | None = None

    async def _answer(self, messages: list[ModelMessage]) -> Any:
        self.told = list(messages)
        self.next.set()
        await self.hold.wait()
        return "Carrying on."

    async def start(self, *children: _Child, run_id: str = "r1") -> None:
        request = _factory().post("/agent/", data=_body(run_id), content_type="application/json")
        response = await _route(self.server, "endpoint")(request)
        self.stream = asyncio.ensure_future(self._read(response))
        for child in children:
            await _within(child.entered.wait())

    async def _read(self, response: Any) -> None:
        async for chunk in response:
            self.sent.append(chunk if isinstance(chunk, str) else chunk.decode())

    async def stop(self, delegation_id: str = "call-1") -> tuple[int, dict[str, Any]]:
        return await self.post(f"delegations/{delegation_id}/stop/", None)

    async def post(self, path: str, body: Any) -> tuple[int, dict[str, Any]]:
        try:
            match = URLResolver(RegexPattern(r"^"), self.server.urls[0]).resolve(
                f"threads/t1/{path}"
            )
        except Resolver404:
            return 404, {}
        data = b"" if body is None else json.dumps(body)
        request = _factory().post("/", data=data, content_type="application/json")
        response = await _within(match.func(request, *match.args, **match.kwargs))
        return response.status_code, json.loads(response.content)

    async def task_id(self) -> str:
        view = _route(self.server, "thread_tasks")
        response = await view(_factory().get("/"), thread_id="t1", action="list")
        return json.loads(response.content)["tasks"][0]["task_id"]

    async def events(self) -> list[dict[str, Any]]:
        assert self.stream is not None
        await asyncio.wait({self.stream}, timeout=_WAIT)
        events = _events("".join(self.sent))
        assert self.stream.done(), f"the run never ended; its last event is {events[-1]['type']}"
        return events

    def returned(self) -> dict[str, str]:
        """What each delegate call returned to the parent, by call id."""
        return {
            part.tool_call_id: str(part.content)
            for message in self.told
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        }

    def reported(self) -> list[str]:
        """The body of each task output frame the parent model reads, tagged either way."""
        return [
            block[1].content
            for message in self.told
            for part in message.parts
            if isinstance(block := getattr(part, "content", None), list)
            and "task_output" in str(getattr(block[0], "content", ""))
        ]


async def _within(work: Any) -> Any:
    return await asyncio.wait_for(work, _WAIT)


def _steps(events: list[dict[str, Any]], phase: str) -> list[dict[str, Any]]:
    steps = [e["value"] for e in events if e.get("name") == SUBAGENT_EVENT_NAME]
    return [step for step in steps if step["phase"] == phase]


def _story(events: list[dict[str, Any]]) -> list[str]:
    """The delegations' opens, stop steps and closes, in stream order."""
    story = []
    for event in events:
        value = event.get("value")
        phase = value["phase"] if event.get("name") == SUBAGENT_EVENT_NAME else ""
        if event["type"].startswith("SUBAGENT_"):
            story.append(event["type"] + (f":{event['code']}" if "code" in event else ""))
        elif phase in ("stoppable", "stop_requested", "cancel_requested"):
            story.append(phase)
    return story


def _answers(events: list[dict[str, Any]], child: str = "researcher") -> list[tuple[Any, ...]]:
    """What the child's own call was told, and where: before the delegation closed or after it."""
    kinds = [e["type"] for e in events]
    closed = kinds.index("SUBAGENT_ERROR")
    return [
        (event.get("outcome"), event["content"], index < closed)
        for index, event in enumerate(events)
        if event["type"] == "TOOL_CALL_RESULT" and event["toolCallId"] == f"{child}-1"
    ]


_INTERRUPTED = ("interrupted", INTERRUPTED_TOOL_RETURN_CONTENT, True)


def _conforms(body: dict[str, Any], shape: str) -> None:
    Draft202012Validator({**_SCHEMA, "$ref": f"#/$defs/{shape}"}).validate(body)


@pytest.mark.django_db(transaction=True)
async def test_a_person_stops_a_delegation_and_the_run_goes_on() -> None:
    child = _Child()
    run = _Run(child)
    await run.start(child)

    status, body = await run.stop()

    assert (status, body) == (
        202,
        {"thread_id": "t1", "delegation_id": "call-1", "stop_requested": True},
    )
    events = await run.events()
    assert events[-1]["type"] == "RUN_FINISHED"
    assert "RUN_ERROR" not in {e["type"] for e in events}
    assert _story(events) == [
        "SUBAGENT_STARTED",
        "stoppable",
        "stop_requested",
        "SUBAGENT_ERROR:cancelled",
    ]
    assert run.returned() == {"call-1": _words("researcher")}
    assert _answers(events) == [_INTERRUPTED]
    assert _steps(events, "stoppable") == [
        {
            "delegationId": "call-1",
            "agent": "researcher",
            "phase": "stoppable",
            "status": "researcher: working",
            "tool": None,
        }
    ]
    assert _steps(events, "stop_requested") == [
        {
            "delegationId": "call-1",
            "agent": "researcher",
            "phase": "stop_requested",
            "status": "researcher: stop requested by you",
            "tool": None,
            "source": "user",
        }
    ]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("control", [None, TaskControl()], ids=["plain", "task-controlled"])
async def test_a_second_click_is_stopping_and_a_late_one_finds_no_delegation(
    control: TaskControl | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    child = _Child()
    child.clean.clear()
    run = _Run(child, control=control)
    run.hold.clear()
    await run.start(child)

    first = asyncio.ensure_future(run.stop())
    await asyncio.wait({asyncio.ensure_future(child.stopping.wait())}, timeout=5)
    assert child.stopping.is_set(), first
    second = await run.stop()
    move_the_clock_on(monkeypatch, 5)
    await asyncio.sleep(0.01)  # so that a limit on the first stop would end it
    assert control is None or not first.done()
    child.clean.set()
    accepted = await _within(first)
    await _within(run.next.wait())
    late = await run.stop()
    never = await run.stop("call-9")
    run.hold.set()
    events = await run.events()

    assert accepted[0] == 202
    assert (second[0], second[1]["reason"]) == (409, "stopping")
    assert late == (
        404,
        {
            "error": "the run has no running delegation by that id",
            "reason": "no_delegation",
            "thread_id": "t1",
            "delegation_id": "call-1",
        },
    )
    assert (never[0], never[1]["reason"]) == (404, "no_delegation")
    for refused in (second, late, never):
        _conforms(refused[1], "taskRefusal")
    assert len(_steps(events, "stop_requested")) == 1
    assert child.cleaned


@pytest.mark.django_db(transaction=True)
async def test_a_delegation_that_finished_by_itself_is_no_delegation() -> None:
    child = _Child()
    run = _Run(child)
    run.hold.clear()
    await run.start(child)
    child.release.set()
    await _within(run.next.wait())

    status, body = await run.stop()
    run.hold.set()
    events = await run.events()

    assert (status, body.get("reason")) == (404, "no_delegation")
    assert _story(events) == ["SUBAGENT_STARTED", "stoppable", "SUBAGENT_FINISHED"]


@pytest.mark.django_db(transaction=True)
async def test_a_stop_on_a_thread_with_no_run_is_refused() -> None:
    status, body = await _Run(_Child()).stop()

    assert (status, body.get("reason"), body.get("delegation_id")) == (404, "no_run", "call-1")


@pytest.mark.django_db(transaction=True)
async def test_a_parallel_delegation_keeps_its_result() -> None:
    first, second = _Child("researcher"), _Child("auditor")
    run = _Run(first, second)
    await run.start(first, second)

    status, _ = await run.stop("call-1")
    assert status == 202
    second.release.set()
    events = await run.events()

    assert run.returned() == {"call-1": _words("researcher"), "call-2": "auditor found it."}
    assert events[-1]["type"] == "RUN_FINISHED"
    closes = {e["subagentRunId"]: e["type"] for e in events if e["type"].startswith("SUBAGENT_")}
    assert closes == {"subagent-call-1": "SUBAGENT_ERROR", "subagent-call-2": "SUBAGENT_FINISHED"}
    assert _answers(events) == [_INTERRUPTED]
    assert [answer[:2] for answer in _answers(events, "auditor")] == [(None, "Dug.")]


async def _by_stop(run: _Run, child: _Child) -> int:
    return (await run.stop())[0]


async def _by_force(run: _Run, child: _Child) -> int:
    return (await run.post(f"tasks/{await run.task_id()}/cancel/", {"force": True}))[0]


async def _by_cancel(run: _Run, child: _Child) -> int:
    status, _ = await run.post(f"tasks/{await run.task_id()}/cancel/", {"force": False})
    child.release.set()
    return status


_STOPS = pytest.mark.parametrize(
    ("stop", "said"),
    [
        (_by_stop, ["cancel_requested", "stop_requested"]),
        (_by_force, ["cancel_requested", "stop_requested"]),
        (_by_cancel, ["cancel_requested"]),
    ],
    ids=["stop", "force", "cancel"],
)


@pytest.mark.django_db(transaction=True)
@_STOPS
async def test_a_stopped_foreground_task_gives_the_parent_the_same_words(
    stop: Callable[[_Run, _Child], Any], said: list[str]
) -> None:
    child = _Child()
    run = _Run(child, control=TaskControl())
    await run.start(child)

    status = await stop(run, child)

    assert status == 202
    events = await run.events()
    told = run.returned()["call-1"]
    assert told.partition("\n")[2] == _words("researcher")
    assert "(cancelled)" in told.partition("\n")[0]
    assert _story(events) == [
        "SUBAGENT_STARTED",
        "stoppable",
        *said,
        "SUBAGENT_ERROR:cancelled",
    ]
    answer = (None, "Dug.", True) if stop is _by_cancel else _INTERRUPTED
    assert _answers(events) == [answer]
    assert events[-1]["type"] == "RUN_FINISHED"


@pytest.mark.django_db(transaction=True)
@_STOPS
async def test_a_stopped_background_task_reports_the_same_words(
    stop: Callable[[_Run, _Child], Any], said: list[str]
) -> None:
    child = _Child()
    run = _Run(child, delegate=_delegations("researcher", background=True), control=TaskControl())
    await run.start(child)

    status = await stop(run, child)

    assert status == 202
    events = await run.events()
    assert run.reported() == [_words("researcher")]
    assert "running in the background" in run.returned()["call-1"]
    assert _story(events)[-1] == "SUBAGENT_ERROR:cancelled"
    answer = (None, "Dug.", True) if stop is _by_cancel else _INTERRUPTED
    assert _answers(events) == [answer]
    assert events[-1]["type"] == "RUN_FINISHED"


@pytest.mark.django_db(transaction=True)
async def test_a_task_that_finishes_after_a_soft_cancel_keeps_its_result() -> None:
    asked = asyncio.Event()

    async def last_answer(messages: list[ModelMessage]) -> Any:
        child.entered.set()
        await asked.wait()
        return "Found it anyway."

    child = _Child()
    child.agent.model = _model(last_answer)
    run = _Run(child, control=TaskControl())
    await run.start(child)

    await run.post(f"tasks/{await run.task_id()}/cancel/", {"force": False})
    asked.set()
    events = await run.events()

    assert "Found it anyway." in run.returned()["call-1"]
    assert "A person stopped" not in str(run.told)
    assert _story(events)[-1] == "SUBAGENT_FINISHED"


@pytest.mark.django_db(transaction=True)
async def test_a_task_the_model_cancelled_is_not_said_to_be_a_persons_stop() -> None:
    child = _Child()

    async def cancel(messages: list[ModelMessage]) -> Any:
        await child.entered.wait()
        args = {"task_id": await run.task_id(), "force": True}
        return _call("cancel_task", args, "call-2")

    run = _Run(
        child,
        delegate=_delegations("researcher", background=True),
        control=TaskControl(),
        then=(cancel,),
    )
    await run.start(child)
    events = await run.events()

    assert _story(events)[-1] == "SUBAGENT_ERROR:cancelled"
    assert "A person stopped" not in str(run.told)


@pytest.mark.django_db(transaction=True)
async def test_a_task_that_cancelled_itself_is_not_said_to_be_a_persons_stop() -> None:
    async def gives_up(messages: list[ModelMessage]) -> Any:
        raise RunCancelled("the child gave up")

    child = _Child()
    child.agent.model = _model(gives_up)
    run = _Run(child, control=TaskControl())
    await run.start()
    events = await run.events()

    assert _story(events)[-1] == "SUBAGENT_ERROR:cancelled"
    assert "(cancelled)" in run.returned()["call-1"]
    assert "A person stopped" not in str(run.told)


@pytest.mark.django_db(transaction=True)
async def test_a_nested_task_is_stopped_by_its_own_row() -> None:
    inner = _Child("digger")
    heard: list[str] = []

    async def hears(messages: list[ModelMessage]) -> Any:
        heard.append(str(messages))
        return "No dig."

    outer = _Child()
    outer.agent = Agent(
        _model(_said(_call("delegate_task", {"agent_name": "digger", "task": "Go."}, "in")), hears),
        name="researcher",
        description="Delegates.",
        capabilities=[
            SubAgentObserver(
                SubAgents(
                    agents=[SubAgent(inner.agent)], agent_folders=None, task_control=TaskControl()
                )
            )
        ],
    )
    run = _Run(outer, control=TaskControl())
    await run.start(inner)

    status, _ = await run.stop("in")
    assert status == 202
    events = await run.events()

    assert _words("digger") in heard[0]
    assert "No dig." in run.returned()["call-1"]
    assert [s["delegationId"] for s in _steps(events, "stoppable")] == ["call-1", "in"]


@pytest.mark.django_db(transaction=True)
async def test_an_applications_own_observer_is_still_told_once_per_notice() -> None:
    settled: list[str] = []

    async def observer(event: Any) -> None:
        if event.event is None and event.task.status == "finished":
            settled.append(event.task.output)

    async with DelegationTasks(observer=observer).opened() as owner:
        for run_id in ("r1", "r2"):
            child = _Child()
            run = _Run(child, control=TaskControl())
            with owner.bind():
                await run.start(child, run_id=run_id)
            assert (await run.stop())[0] == 202
            await run.events()

    assert settled == [_words("researcher")] * 2


class _DelegateCall:
    tool_name = "delegate_task"
    tool_call_id = "call-1"


async def _delegated(
    handler: Callable[[LiveTasks], Any], *, streaming: bool = True
) -> tuple[Any, LiveTasks, list[str]]:
    """The observer's own hook around ``handler``, with a run's live handle and sink bound."""
    live, sink = LiveTasks(asyncio.get_running_loop()), asyncio.Queue[BaseEvent]()
    observer = SubAgentObserver(SubAgents(agents=[SubAgent(_Child().agent)], agent_folders=None))
    tokens = RUN_TASKS.set(live), SUBAGENT_SINK.set(sink if streaming else None)

    async def run(_args: Any) -> Any:
        return await handler(live)

    try:
        result = await observer.wrap_tool_execute(
            None,
            call=_DelegateCall(),
            tool_def=None,
            args={"agent_name": "researcher"},
            handler=run,
        )
    except asyncio.CancelledError as cancelled:
        result = cancelled
    finally:
        RUN_TASKS.reset(tokens[0])
        SUBAGENT_SINK.reset(tokens[1])
    events = [sink.get_nowait() for _ in range(sink.qsize())]
    wire = [e.model_dump(mode="json", by_alias=True, exclude_none=True) for e in events]
    return result, live, _story(wire)


async def test_a_stop_that_lands_as_the_delegate_finishes_keeps_the_result() -> None:
    async def finishing(live: LiveTasks) -> str:
        await live.stop("call-1")
        return "Found it."

    result, _, story = await _delegated(finishing)
    await anyio.sleep(0)

    assert result == "Found it."
    assert story == ["SUBAGENT_STARTED", "stoppable", "stop_requested", "SUBAGENT_FINISHED"]
    task = asyncio.current_task()
    assert task is not None and task.cancelling() == 0


async def test_a_delegation_after_the_stream_ended_is_out_of_a_stops_reach() -> None:
    async def finishing(live: LiveTasks) -> str:
        with pytest.raises(TaskControlRefused, match="no running delegation"):
            await live.stop("call-1")
        return "Found it."

    result, _, story = await _delegated(finishing, streaming=False)

    assert (result, story) == ("Found it.", [])


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("control", [None, TaskControl()], ids=["plain", "task-controlled"])
async def test_nothing_is_stoppable_on_a_mount_whose_runs_are_not_live(
    control: TaskControl | None,
) -> None:
    config = build_ag_ui_config(heartbeat_seconds=0, live_reattach=False)
    child = _Child()
    run = _Run(child, control=control, config=config)
    await run.start(child)

    status, body = await run.stop()
    child.release.set()
    events = await run.events()

    assert (status, body.get("reason")) == (404, "not_live_here")
    assert _story(events) == ["SUBAGENT_STARTED", "SUBAGENT_FINISHED"]


async def test_a_started_task_the_stop_does_not_reach_is_not_stoppable() -> None:
    sink = asyncio.Queue[BaseEvent]()
    cards = {"t1": SubAgentDelegation("call-1", "researcher")}
    observer = SubAgentObserver(SubAgents(agents=[SubAgent(_Child().agent)], agent_folders=None))
    tokens = (
        RUN_TASKS.set(LiveTasks(asyncio.get_running_loop())),
        SUBAGENT_SINK.set(sink),
        SUBAGENT_TASKS.set(cards),
    )
    try:
        event = TaskStartedEvent(task_id="t1", agent_name="researcher")
        await observer.on_event(None, event=event)
    finally:
        RUN_TASKS.reset(tokens[0])
        SUBAGENT_SINK.reset(tokens[1])
        SUBAGENT_TASKS.reset(tokens[2])

    assert [type(sink.get_nowait()) for _ in range(sink.qsize())] == [SubagentStartedEvent]


async def test_an_outer_cancel_wins_over_a_stop() -> None:
    async def cancelled(live: LiveTasks) -> None:
        await live.stop("call-1")
        task = asyncio.current_task()
        assert task is not None
        task.cancel()
        await asyncio.Event().wait()

    delegated = asyncio.ensure_future(_delegated(cancelled))
    result, live, story = await _within(delegated)

    assert isinstance(result, asyncio.CancelledError)
    assert story == ["SUBAGENT_STARTED", "stoppable", "stop_requested", "SUBAGENT_ERROR"]
    with pytest.raises(TaskControlRefused, match="no running delegation"):
        await live.stop("call-1")


@pytest.mark.django_db(transaction=True)
async def test_a_stream_read_through_a_process_that_cannot_stop_the_run_is_not_stoppable() -> None:
    child = _Child()
    owner, other = _Run(child), _Run(_Child())
    await owner.start(child)
    request = _factory().get("/", headers={"Accept": "text/event-stream"})
    response = await _route(other.server, "thread_events")(request, thread_id="t1")
    heard: list[str] = []

    async def listen() -> None:
        async for chunk in response:
            heard.append(chunk if isinstance(chunk, str) else chunk.decode())

    listener = asyncio.ensure_future(listen())
    while "SUBAGENT_STARTED" not in "".join(heard):
        await asyncio.sleep(0.02)
    status, _ = await other.stop()
    child.release.set()
    through_owner = _story(await owner.events())
    await _within(listener)

    assert status == 404
    assert _story(_events("".join(heard))) == ["SUBAGENT_STARTED", "SUBAGENT_FINISHED"]
    assert through_owner == ["SUBAGENT_STARTED", "stoppable", "SUBAGENT_FINISHED"]


@pytest.mark.parametrize("same_loop", [True, False])
@pytest.mark.django_db(transaction=True)
async def test_a_page_and_a_stream_read_where_the_run_is_live_are_stoppable(
    same_loop: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not same_loop:
        monkeypatch.setattr(LiveRuns, "find", lambda *_args, **_options: None)
    child = _Child()
    run = _Run(child)
    await run.start(child)
    view = _route(run.server, "thread_events")
    page = await view(_factory().get("/?after=0"), thread_id="t1")
    stream = await view(
        _factory().get("/", headers={"Accept": "text/event-stream"}), thread_id="t1"
    )
    child.release.set()
    heard = await _within(_drain(stream))

    paged = [entry["event"] for entry in json.loads(page.content)["events"]]
    assert _story(paged) == ["SUBAGENT_STARTED", "stoppable"]
    assert _story(_events(heard)) == ["SUBAGENT_STARTED", "stoppable", "SUBAGENT_FINISHED"]
    await run.events()


@pytest.mark.django_db(transaction=True)
async def test_pages_that_differ_in_stoppable_have_different_etags() -> None:
    child = _Child()
    run, other = _Run(child), _Run(_Child())
    await run.start(child)
    read = _route(run.server, "thread_events")
    first = json.loads((await read(_factory().get("/?after=0"), thread_id="t1")).content)
    (last,) = [e["seq"] for e in first["events"] if _story([e["event"]]) == ["stoppable"]]
    pages = [
        await _route(server, "thread_events")(
            _factory().get(f"/?after=0&limit={last}"), thread_id="t1"
        )
        for server in (run.server, other.server)
    ]
    child.release.set()
    await run.events()

    here, elsewhere = (json.loads(page.content) for page in pages)
    assert here["after"] == elsewhere["after"] == last
    assert here["events"] != elsewhere["events"]
    assert pages[0]["ETag"] != pages[1]["ETag"]


def _closes(events: list[BaseEvent]) -> dict[str, str]:
    """How each delegation closed, by call id: its event type and code."""
    return {
        e.subagent_run_id.removeprefix("subagent-"): f"{e.type.value}:{getattr(e, 'code', None)}"
        for e in events
        if e.type.value in ("SUBAGENT_FINISHED", "SUBAGENT_ERROR")
    }


async def _nested(stop: str | None) -> dict[str, str]:
    """Three plain delegations, each inside the last, then ``stop`` (or an outer cancel)."""
    live, sink = LiveTasks(asyncio.get_running_loop()), asyncio.Queue[BaseEvent]()
    observer = SubAgentObserver(SubAgents(agents=[SubAgent(_Child().agent)], agent_folders=None))
    tokens = RUN_TASKS.set(live), SUBAGENT_SINK.set(sink)

    async def delegate(depth: int) -> Any:
        async def run(_args: Any) -> Any:
            if depth < 3:
                return await delegate(depth + 1)
            if stop is None:
                task = asyncio.current_task()
                assert task is not None
                task.cancel()
            else:
                await live.stop(stop)
            await asyncio.Event().wait()

        call = SimpleNamespace(tool_name="delegate_task", tool_call_id=f"call-{depth}")
        args = {"agent_name": "researcher"}
        return await observer.wrap_tool_execute(
            None, call=call, tool_def=None, args=args, handler=run
        )

    try:
        await delegate(1)
    except asyncio.CancelledError:
        pass
    finally:
        RUN_TASKS.reset(tokens[0])
        SUBAGENT_SINK.reset(tokens[1])
    return _closes([sink.get_nowait() for _ in range(sink.qsize())])


_CANCELLED = "SUBAGENT_ERROR:cancelled"


@pytest.mark.parametrize(
    ("stop", "closed"),
    [
        ("call-1", {"call-3": _CANCELLED, "call-2": _CANCELLED, "call-1": _CANCELLED}),
        (
            "call-2",
            {"call-3": _CANCELLED, "call-2": _CANCELLED, "call-1": "SUBAGENT_FINISHED:None"},
        ),
        (None, {f"call-{n}": "SUBAGENT_ERROR:None" for n in (1, 2, 3)}),
    ],
    ids=["outer", "middle", "run-cancelled"],
)
async def test_a_delegation_inside_a_stopped_one_closes_cancelled_at_every_level(
    stop: str | None, closed: dict[str, str]
) -> None:
    assert await _nested(stop) == closed


async def test_a_delegation_that_fails_by_itself_inside_a_stopped_one_is_not_cancelled() -> None:
    live, sink = LiveTasks(asyncio.get_running_loop()), asyncio.Queue[BaseEvent]()
    observer = SubAgentObserver(SubAgents(agents=[SubAgent(_Child().agent)], agent_folders=None))
    tokens = RUN_TASKS.set(live), SUBAGENT_SINK.set(sink)

    async def delegate(call_id: str, handler: Any) -> Any:
        call = SimpleNamespace(tool_name="delegate_task", tool_call_id=call_id)
        args = {"agent_name": "researcher"}
        return await observer.wrap_tool_execute(
            None, call=call, tool_def=None, args=args, handler=handler
        )

    async def fails(_args: Any) -> Any:
        await live.stop("call-1")
        raise ValueError("no such page")

    try:
        with pytest.raises(ValueError, match="no such page"):
            await delegate("call-1", lambda _args: delegate("call-2", fails))
    finally:
        RUN_TASKS.reset(tokens[0])
        SUBAGENT_SINK.reset(tokens[1])

    closed = _closes([sink.get_nowait() for _ in range(sink.qsize())])
    assert closed["call-2"] == "SUBAGENT_ERROR:None"


async def test_a_stop_reaches_the_delegation_still_running_beside_a_twin_that_closed() -> None:
    live, sink = LiveTasks(asyncio.get_running_loop()), asyncio.Queue[BaseEvent]()
    observer = SubAgentObserver(SubAgents(agents=[SubAgent(_Child().agent)], agent_folders=None))
    tokens = RUN_TASKS.set(live), SUBAGENT_SINK.set(sink)
    leave = asyncio.Event()

    async def twin(held: Any) -> Any:
        async def run(_args: Any) -> str:
            await held.wait()
            return "Found it."

        args = {"agent_name": "researcher"}
        return await observer.wrap_tool_execute(
            None, call=_DelegateCall(), tool_def=None, args=args, handler=run
        )

    try:
        first = asyncio.ensure_future(twin(leave))
        await anyio.sleep(0)
        second = asyncio.ensure_future(twin(asyncio.Event()))
        await anyio.sleep(0)
        leave.set()
        assert await _within(first) == "Found it."
        await live.stop("call-1")
        result = await _within(second)
    finally:
        RUN_TASKS.reset(tokens[0])
        SUBAGENT_SINK.reset(tokens[1])

    assert result == _words("researcher")


@pytest.mark.django_db(transaction=True)
async def test_a_stop_then_a_cancel_ends_the_run_cancelled_without_another_model_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(run_owner_module, "_WATCH_SECONDS", 0.01)
    outcomes: list[Any] = []
    finish = DefaultRunStore.finish

    async def recording(
        self: DefaultRunStore, thread_id: str, run_id: str, outcome: Any, **kw: Any
    ) -> Any:
        outcomes.append(outcome)
        return await finish(self, thread_id, run_id, outcome, **kw)

    monkeypatch.setattr(DefaultRunStore, "finish", recording)
    child = _Child()
    child.clean.clear()
    run = _Run(child)
    await run.start(child)

    stopped = await run.stop()
    await _within(child.stopping.wait())
    cancelled = await run.post("cancel/", None)
    await asyncio.sleep(0.2)
    child.clean.set()
    events = await run.events()

    assert (stopped[0], cancelled[0]) == (202, 202)
    assert _story(events)[-1].startswith("SUBAGENT_ERROR")
    assert outcomes == [RunOutcome.CANCELLED]
    assert not run.next.is_set()
    assert run.told == []
