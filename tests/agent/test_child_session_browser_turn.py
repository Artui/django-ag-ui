from __future__ import annotations

import json
import re
from contextlib import nullcontext
from typing import Any

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.http import StreamingHttpResponse
from django_spec_agents import ToolGuardConfig
from django_spec_agents.child_sessions.child_report import _USER_JOINED
from django_spec_agents.child_sessions.types.inbound_kind import InboundKind
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_inbound_queue import DefaultInboundQueue
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models import StoredConversation
from django_spec_agents.persistence.null_conversation_store import NullConversationStore
from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from django_ag_ui import AGUIServer, ToolRegistry, tool
from django_ag_ui.agent.agui_headless_runner import AGUIHeadlessRunner
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.agent.worker_queue import WorkerQueue
from tests.authed_request_factory import AuthedRequestFactory, authenticated_user
from tests.queued_by_an_older_release import queued_by_an_older_release

_PARENT = ThreadRef("t-parent", "planner")
_LINEAGE = ChildLineageRecord(root=_PARENT, depth=1, tools=["lookup", "write"], gated=["write"])


def _registry(calls: list[str]) -> ToolRegistry:
    registry = ToolRegistry()

    @tool(registry)
    def lookup(key: str) -> str:
        """Look a key up."""
        calls.append(f"lookup {key}")
        return key

    @tool(registry)
    def write(key: str) -> str:
        """Write a key."""
        calls.append(f"write {key}")
        return key

    @tool(registry)
    def wider(key: str) -> str:
        """A tool the parent never had."""
        calls.append(f"wider {key}")
        return key

    return registry


def _model(offered: list[list[str]], *, call: str | None) -> FunctionModel:
    async def stream_fn(messages: list, info: AgentInfo) -> Any:
        offered.append(sorted(t.name for t in info.function_tools))
        if call is not None and len(offered) == 1:
            yield {0: DeltaToolCall(name=call, json_args='{"key": "k"}', tool_call_id="c1")}
        else:
            yield "done"

    return FunctionModel(stream_function=stream_fn)


def _server(calls: list[str], offered: list[list[str]], **overrides: Any) -> AGUIServer:
    options: dict[str, Any] = {
        "model": _model(offered, call=overrides.pop("call", None)),
        "csrf_exempt": True,
        "conversation_store": DefaultConversationStore(),
        "run_store": DefaultRunStore(),
        "config": build_ag_ui_config(heartbeat_seconds=0),
        "id": "helper",
        "inbound_queue": DefaultInboundQueue(),
    }
    options.update(overrides)
    return AGUIServer(_registry(calls), **options)


def _body(thread_id: str) -> bytes:
    return json.dumps(
        {
            "threadId": thread_id,
            "runId": "r-browser",
            "state": {},
            "messages": [{"id": "u1", "role": "user", "content": "go on"}],
            "tools": [],
            "context": [],
            "forwardedProps": {},
        }
    ).encode()


async def _turn(server: AGUIServer, thread_id: str) -> str:
    patterns, _, _ = server.urls
    view = next(p for p in patterns if p.name == "endpoint").callback
    request = AuthedRequestFactory().post(
        "/agent/", data=_body(thread_id), content_type="application/json"
    )
    response = await view(request)
    assert isinstance(response, StreamingHttpResponse)
    chunks = [c if isinstance(c, str) else c.decode() async for c in response.streaming_content]
    return "".join(chunks)


async def _seed_child(thread_id: str, *, lineage: ChildLineageRecord | None = _LINEAGE) -> Any:
    request = AuthedRequestFactory().get("/")
    child = Conversation(thread_id, messages=[], owner_id="1", parent=_PARENT, lineage=lineage)
    await DefaultConversationStore().save(child, request=request)
    return request


@pytest.mark.django_db(transaction=True)
async def test_a_browser_turn_into_a_child_sees_only_its_parents_tools() -> None:
    calls: list[str] = []
    offered: list[list[str]] = []
    await _seed_child("t-child")

    await _turn(_server(calls, offered), "t-child")

    assert offered[0] == ["lookup", "write"]


@pytest.mark.django_db(transaction=True)
async def test_a_tool_the_parent_gated_still_asks_for_approval_in_a_browser_turn() -> None:
    calls: list[str] = []
    queue = DefaultInboundQueue()
    request = await _seed_child("t-child")

    body = await _turn(_server(calls, [], call="write", inbound_queue=queue), "t-child")

    assert '"type":"interrupt"' in body
    assert calls == []
    assert await queue.pending(_PARENT, request=request) == []


@pytest.mark.django_db(transaction=True)
async def test_a_browser_turn_into_a_child_reports_to_its_parent_when_it_settles() -> None:
    queue = DefaultInboundQueue()
    request = await _seed_child("t-child")

    await _turn(_server([], [], inbound_queue=queue), "t-child")

    reports = await queue.pending(_PARENT, request=request)
    assert [(m.kind, m.sender) for m in reports] == [
        (InboundKind.REPORT, ThreadRef("t-child", "helper"))
    ]
    assert _USER_JOINED in reports[0].body["text"]


@pytest.mark.django_db(transaction=True)
async def test_a_thread_with_no_lineage_keeps_every_tool() -> None:
    offered: list[list[str]] = []
    await _seed_child("t-plain", lineage=None)

    await _turn(_server([], offered), "t-plain")

    assert offered[0] == ["lookup", "wider", "write"]


@pytest.mark.django_db(transaction=True)
async def test_a_lineage_with_no_parent_runs_on_a_mount_with_no_queue() -> None:
    offered: list[list[str]] = []
    request = AuthedRequestFactory().get("/")
    orphan = Conversation("t-orphan", messages=[], owner_id="1", lineage=_LINEAGE)
    await DefaultConversationStore().save(orphan, request=request)

    await _turn(_server([], offered, inbound_queue=None), "t-orphan")

    assert offered[0] == ["lookup", "wider", "write"]


@pytest.mark.django_db(transaction=True)
async def test_a_child_turn_on_a_mount_with_no_queue_is_refused() -> None:
    await _seed_child("t-child")

    with pytest.raises(ImproperlyConfigured, match="needs its mount's id= and inbound_queue="):
        await _turn(_server([], [], inbound_queue=None), "t-child")


def test_an_inbound_queue_needs_the_mounts_id() -> None:
    with pytest.raises(ImproperlyConfigured, match=r"inbound_queue=\) needs id="):
        _server([], [], id=None)


def _greedy_model(offered: list[list[str]]) -> FunctionModel:
    """Writes until two calls have run, and takes the wider tool whenever it is offered."""

    async def stream_fn(messages: list, info: AgentInfo) -> Any:
        offered.append(sorted(t.name for t in info.function_tools))
        done = [p for m in messages for p in m.parts if isinstance(p, ToolReturnPart)]
        if len(done) > 1:
            yield "done"
            return
        key = json.dumps({"key": f"k{len(done) + 1}"})
        yield {0: DeltaToolCall(name="write", json_args=key, tool_call_id=f"c{len(done) + 1}")}
        if "wider" in offered[-1] and done:
            yield {1: DeltaToolCall(name="wider", json_args=key, tool_call_id="w1")}

    return FunctionModel(stream_function=stream_fn)


async def _approve(
    server: AGUIServer, route: str, *, detach: bool = False, key: str = "k1"
) -> tuple[int, str]:
    """Approve the child's parked ``write``; the main endpoint is posted the call it answers."""
    view = next(p for p in server.urls[0] if p.name == route).callback
    at = {"resume_from": "r-browser"} if route == "resume" else {}
    call = {
        "id": "c1",
        "type": "function",
        "function": {"name": "write", "arguments": json.dumps({"key": key})},
    }
    body = json.loads(_body("t-child"))
    body["messages"] = [] if at else [*body["messages"], _assistant(call)]
    approval = {"interruptId": "int-c1", "status": "resolved", "payload": {"approved": True}}
    body |= {"runId": "r-answer", "resume": [approval], "forwardedProps": {"detach": detach}}
    request = AuthedRequestFactory().post(
        "/agent/", data=json.dumps(body), content_type="application/json"
    )
    response = await view(request, **at)
    if not isinstance(response, StreamingHttpResponse):
        return response.status_code, response.content.decode()
    chunks = [c if isinstance(c, str) else c.decode() async for c in response.streaming_content]
    return response.status_code, "".join(chunks)


def _assistant(call: dict[str, Any]) -> dict[str, Any]:
    return {"id": "a1", "role": "assistant", "toolCalls": [call]}


async def _delete_child(server: AGUIServer) -> None:
    request = AuthedRequestFactory().delete("/")
    await server.delete_conversation("t-child", request=request)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("route", ["resume", "endpoint"])
@pytest.mark.parametrize(
    ("purged", "expected", "error"),
    [(False, 404, "no resumable run|no call is held"), (True, 409, "that thread cannot be run")],
    ids=["deleted", "purged"],
)
async def test_an_answer_to_a_deleted_childs_parked_call_is_refused(
    purged: bool, expected: int, error: str, route: str
) -> None:
    calls: list[str] = []
    offered: list[list[str]] = []
    await _seed_child("t-child")
    server = _server(calls, [], model=_greedy_model(offered), step_store=DefaultStepStore)
    assert '"type":"interrupt"' in await _turn(server, "t-child")
    if purged:  # a host's own cleanup of the rows ends no wait
        await StoredConversation.objects.filter(thread_id="t-child").adelete()
    else:
        await _delete_child(server)

    status, body = await _approve(server, route)

    assert (status, calls, len(offered)) == (expected, [], 1)
    assert re.search(error, body)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("route", ["resume", "endpoint"])
async def test_an_answer_to_a_kept_childs_parked_call_keeps_its_parents_limits(route: str) -> None:
    calls: list[str] = []
    offered: list[list[str]] = []
    await _seed_child("t-child")
    server = _server(calls, [], model=_greedy_model(offered), step_store=DefaultStepStore)
    await _turn(server, "t-child")

    status, body = await _approve(server, route)

    assert (status, calls) == (200, ["write k1"])
    assert offered == [["lookup", "write"]] * 2
    assert '"type":"interrupt"' in body


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("older", [False, True], ids=["", "older release"])
@pytest.mark.parametrize("kept", [True, False], ids=["kept", "deleted"])
@pytest.mark.parametrize("route", ["resume", "endpoint"])
async def test_a_queued_answer_is_refused_when_its_child_went_before_a_worker_took_it(
    route: str, kept: bool, older: bool
) -> None:
    class _Late:
        def enqueue(self, *args: Any, **options: Any) -> str:
            return queue.enqueue(*args, **options)

    calls: list[str] = []
    offered: list[list[str]] = []
    await _seed_child("t-child")
    server = _server(
        calls,
        [],
        model=_greedy_model(offered),
        step_store=DefaultStepStore,
        firing_queue=_Late(),
        config=build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=5),
    )
    queue = WorkerQueue(AGUIHeadlessRunner(server))
    await _turn(server, "t-child")
    assert (await _approve(server, route, detach=True))[0] == 200
    assert (len(queue.enqueued), calls) == (1, [])
    if not kept:
        await _delete_child(server)

    if older:
        await queued_by_an_older_release()
    raises = older and not kept
    with pytest.raises(LookupError, match="resumes") if raises else nullcontext():
        await queue.work()

    assert calls == (["write k1"] if kept else [])
    assert offered == [["lookup", "write"]] * (2 if kept else 1)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("route", ["resume", "endpoint"])
async def test_a_mount_that_stores_no_conversations_still_takes_an_answer(route: str) -> None:
    calls: list[str] = []
    guard = ToolGuardConfig(enabled=True, require_approval=("write",))
    server = _server(
        calls,
        [],
        call="write",
        step_store=DefaultStepStore,
        conversation_store=NullConversationStore(),
        config=build_ag_ui_config(heartbeat_seconds=0, tool_guard=guard),
    )
    assert '"type":"interrupt"' in await _turn(server, "t-child")

    status, _ = await _approve(server, route, key="k")

    assert (status, calls) == (200, ["write k"])


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kept", [True, False], ids=["kept", "deleted"])
async def test_a_message_to_a_child_starts_a_run_only_while_its_thread_is_kept(kept: bool) -> None:
    offered: list[list[str]] = []
    queue, child = DefaultInboundQueue(), ThreadRef("t-child", "helper")
    await _seed_child("t-child")
    server = _server([], offered, step_store=DefaultStepStore, inbound_queue=queue)
    if not kept:
        await _delete_child(server)
    request = server.headless_request(authenticated_user())
    await queue.enqueue(child, InboundKind.STEER, {"text": "hi"}, request=request)
    worker = WorkerQueue(AGUIHeadlessRunner(server))

    runner = AGUIHeadlessRunner(server, queue=worker)
    await server.wake(request, "t-child", after=0, runner=runner, timeout=5)
    await worker.work()

    assert offered == ([["lookup", "write"]] if kept else [])
    assert len(worker.enqueued) == (1 if kept else 0)
    assert [m.kind for m in await queue.pending(child, request=request)] == [InboundKind.STEER]


class _HostRunner:
    """A host's own runner, which needs no conversation store."""

    def __init__(self) -> None:
        self.started: list[tuple[str, Any]] = []

    async def start(self, agent_id: str, *args: Any, **options: Any) -> None:
        self.started.append((options["thread_id"], options["lineage"]))


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("stores", [False, True], ids=["no store", "a store"])
async def test_a_message_wakes_an_unstored_thread_only_on_a_mount_that_stores_none(
    stores: bool,
) -> None:
    queue, thread = DefaultInboundQueue(), ThreadRef("t-new", "helper")
    store = DefaultConversationStore() if stores else NullConversationStore()
    server = _server([], [], conversation_store=store, inbound_queue=queue)
    request = server.headless_request(authenticated_user())
    await queue.enqueue(thread, InboundKind.STEER, {"text": "hi"}, request=request)
    runner = _HostRunner()

    await server.wake(request, "t-new", after=0, runner=runner, timeout=5)

    assert runner.started == ([] if stores else [("t-new", None)])
