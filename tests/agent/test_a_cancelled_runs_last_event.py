from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai.capabilities import Toolset
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import ExternalToolset

from django_ag_ui.agent import run_owner
from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.agent.worker_queue import WorkerQueue
from tests.authed_request_factory import AuthedAsyncRequestFactory, authenticated_user

_SSE = {"Accept": "text/event-stream"}
_ASK = {"id": "c1", "type": "function", "function": {"name": "ask", "arguments": "{}"}}
_ASKED = [
    {"id": "u0", "role": "user", "content": "paint it"},
    {"id": "a0", "role": "assistant", "toolCalls": [_ASK]},
]


class _Held:
    """Writes half an answer, then waits to be released; or only makes the call ``calls``."""

    def __init__(self, *, calls: str | None = None) -> None:
        self.calls = calls
        self.speaking, self.release = asyncio.Event(), asyncio.Event()

    def model(self) -> FunctionModel:
        async def stream_fn(messages: list[Any], info: AgentInfo) -> Any:
            if self.calls is not None:
                yield {0: DeltaToolCall(name=self.calls, json_args="{}", tool_call_id="c1")}
                return
            yield "half an answer"
            self.speaking.set()
            await self.release.wait()

        return FunctionModel(stream_function=stream_fn)


def _mount(held: _Held) -> tuple[AGUIServer, AGUIHeadlessRunner, WorkerQueue]:
    class _Late:
        def enqueue(self, spec_name: str, params: Mapping[str, Any], *, actor: Any) -> str:
            return queue.enqueue(spec_name, params, actor=actor)

    server = AGUIServer(
        ToolRegistry(),
        id="a",
        model=held.model(),
        csrf_exempt=True,
        conversation_store=DefaultConversationStore(),
        step_store=DefaultStepStore,
        run_store=DefaultRunStore(),
        firing_queue=_Late(),
        config=build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=300),
    )
    queue = WorkerQueue(AGUIHeadlessRunner(server))
    return server, AGUIHeadlessRunner(server, queue=queue), queue


def _route(server: AGUIServer, name: str) -> Any:
    patterns, _, _ = server.urls
    return next(p.callback for p in patterns if p.name == name)


async def _drain(response: Any) -> str:
    return "".join([c if isinstance(c, str) else c.decode() async for c in response])


def _last(body: str) -> dict[str, Any]:
    """The stream's last event, without the run's ids, its time and its token usage."""
    lines = [line for line in body.splitlines() if line.startswith("data:")]
    event = json.loads(lines[-1].removeprefix("data:"))
    return {k: v for k, v in event.items() if k not in ("threadId", "runId", "timestamp", "usage")}


async def _follow(server: AGUIServer) -> Any:
    request = AuthedAsyncRequestFactory().get("/a/threads/t1/events/", headers=_SSE)
    return await _route(server, "thread_events")(request, thread_id="t1")


async def _ended() -> None:
    request = AuthedAsyncRequestFactory().get("/")
    for _ in range(500):
        state = await DefaultRunStore().get("t1", request=request)
        if state is not None and state.status is not ThreadRunStatus.RUNNING:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("the run never ended")


async def _cancelled(server: AGUIServer, held: _Held) -> list[str]:
    """What a follower of the cancelled run, and one who comes after it, are sent."""
    await asyncio.wait_for(held.speaking.wait(), timeout=10)
    followed = await _follow(server)
    request = AuthedAsyncRequestFactory().post("/a/threads/t1/cancel/")
    assert (await _route(server, "thread_cancel")(request, thread_id="t1")).status_code == 202
    alongside = await asyncio.wait_for(_drain(followed), timeout=10)
    await _ended()
    return [alongside, await _drain(await _follow(server))]


async def _browser_start(server: AGUIServer, **declared: str) -> Any:
    body = {
        "threadId": "t1",
        "runId": "r1",
        "state": {},
        "messages": [{"id": "u1", "role": "user", "content": "go"}],
        "tools": [],
        "context": [],
        "forwardedProps": {"detach": True},
        **declared,
    }
    request = AuthedAsyncRequestFactory().post(
        "/a/", data=json.dumps(body), content_type="application/json"
    )
    return await _route(server, "endpoint")(request)


_CANCELLED = {"type": "RUN_FINISHED", "outcome": {"type": "cancelled"}}


@pytest.fixture(autouse=True)
def _a_cancel_is_seen_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run_owner, "_WATCH_SECONDS", 0.01)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("how", ["started", "queued", "resumed"])
async def test_a_cancelled_headless_run_ends_with_the_cancelled_outcome(how: str) -> None:
    held = _Held()
    server, runner, queue = _mount(held)
    user = authenticated_user()
    options: dict[str, Any] = {"timeout": 60, "thread_id": "t1"}
    if how == "queued":
        await runner.start("a", "go", user, **options)
        running = asyncio.ensure_future(queue.work())
    else:
        if how == "resumed":
            asked = Conversation("t1", messages=_ASKED, owner_id=str(user.pk))
            await DefaultConversationStore().save(asked, request=server.headless_request(user))
            options["answers"] = {"c1": "blue"}
        await AGUIHeadlessRunner(server).start("a", "go", user, **options)
        running = asyncio.ensure_future(asyncio.sleep(0))

    assert [_last(body) for body in await _cancelled(server, held)] == [_CANCELLED] * 2
    await asyncio.wait_for(running, timeout=10)


@pytest.mark.django_db(transaction=True)
async def test_a_finished_headless_run_ends_with_the_success_outcome() -> None:
    held = _Held()
    held.release.set()
    server, _, _ = _mount(held)

    await AGUIHeadlessRunner(server).start(
        "a", "go", authenticated_user(), timeout=60, thread_id="t1"
    )
    await _ended()

    assert _last(await _drain(await _follow(server))) == {
        "type": "RUN_FINISHED",
        "outcome": {"type": "success"},
    }


@pytest.mark.django_db(transaction=True)
async def test_a_headless_run_that_leaves_a_call_to_a_client_names_it_as_it_finishes() -> None:
    server, _, _ = _mount(_Held(calls="pick"))
    picks = Toolset(ExternalToolset([ToolDefinition(name="pick")]))

    await AGUIHeadlessRunner(server).start(
        "a", "go", authenticated_user(), timeout=60, thread_id="t1", capabilities=[picks]
    )
    await _ended()

    assert _last(await _drain(await _follow(server))) == {
        "type": "RUN_FINISHED",
        "outcome": {"type": "success", "pendingToolCallIds": ["c1"]},
    }


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("declared", "last"),
    [({"protocolVersion": "1.0"}, _CANCELLED), ({}, {"type": "RUN_FINISHED"})],
)
async def test_a_cancelled_queued_browser_run_ends_by_what_its_client_declared(
    declared: dict[str, str], last: dict[str, Any]
) -> None:
    held = _Held()
    server, _, queue = _mount(held)
    assert (await _browser_start(server, **declared)).status_code == 200
    running = asyncio.ensure_future(queue.work())

    assert [_last(body) for body in await _cancelled(server, held)] == [last] * 2
    await asyncio.wait_for(running, timeout=10)


@pytest.mark.django_db(transaction=True)
async def test_a_queued_run_cancelled_before_a_worker_takes_it_up_closes_on_an_error() -> None:
    server, _, queue = _mount(_Held())
    await _browser_start(server, protocolVersion="1.0")
    request = AuthedAsyncRequestFactory().post("/a/threads/t1/cancel/")
    assert (await _route(server, "thread_cancel")(request, thread_id="t1")).status_code == 202
    await queue.work()

    last = _last(await asyncio.wait_for(_drain(await _follow(server)), timeout=10))

    assert (last["type"], last["message"]) == ("RUN_ERROR", "the run ended without finishing")
