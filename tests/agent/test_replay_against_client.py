from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
from collections import defaultdict
from pathlib import Path
from typing import Any

import pytest
from ag_ui.core import (
    ActivitySnapshotEvent,
    ReasoningMessageContentEvent,
    ReasoningMessageEndEvent,
    ReasoningMessageStartEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
)
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.persistence.null_conversation_store import NullConversationStore
from django_spec_agents.registry.decorator import tool
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai import RunContext
from pydantic_ai.exceptions import ToolFailed
from pydantic_ai.messages import ToolReturn
from pydantic_ai.models.function import DeltaThinkingPart, DeltaToolCall, FunctionModel
from pydantic_ai.toolsets import FunctionToolset

from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.agent.replay_head import replay_head
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.constants import SENT_BY_TOOL_FIELD
from tests.agent.test_events_view import _body, _drain, _factory, _Gate, _route, _settled, _started
from tests.agent.test_reattach import _logged, _start, _Steps
from tests.agent.test_replay_head import SUBAGENT_RUN, log_of
from tests.agent.test_tool_messages_are_stored import said, thought
from tests.stored_messages import load_messages

_HARNESS = Path(__file__).parent.parent / "fixtures" / "replay_verify"
_USER = {"id": "u-r1", "role": "user", "content": "hi"}

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None or not (_HARNESS / "node_modules").is_dir(),
    reason="needs node and `npm ci` in tests/fixtures/replay_verify; the CI replay job runs it",
)


def _scenario() -> tuple[ToolRegistry, FunctionModel]:
    registry = ToolRegistry()

    @tool(registry)
    def lookup(city: str) -> str:
        """Look a city up."""
        return f"{city} is sunny"

    turns = {"n": 0}

    async def stream_fn(messages: list, info: Any) -> Any:
        turns["n"] += 1
        if turns["n"] == 1:
            yield {0: DeltaThinkingPart(content="which city")}
            yield {1: DeltaThinkingPart(content=" is meant")}
            yield "Checking the weather"
            yield {2: DeltaToolCall(name="lookup", json_args='{"city":', tool_call_id="c1")}
            yield {2: DeltaToolCall(json_args=' "Oslo"}')}
        else:
            yield "Oslo is sunny; "
            yield "shall I book?"
            yield {1: DeltaToolCall(name="confirm", json_args='{"what":', tool_call_id="c2")}
            yield {1: DeltaToolCall(json_args=' "a trip"}')}

    return registry, FunctionModel(stream_function=stream_fn)


def _with_client_tool(body: bytes) -> bytes:
    data = json.loads(body)
    schema = {"type": "object", "properties": {"what": {"type": "string"}}}
    data["tools"] = [{"name": "confirm", "description": "Ask first.", "parameters": schema}]
    return json.dumps(data).encode()


def _server(registry: ToolRegistry, model: Any, run_store: DefaultRunStore) -> AGUIServer:
    return AGUIServer(
        registry,
        model=model,
        csrf_exempt=True,
        conversation_store=DefaultConversationStore(),
        run_store=run_store,
        config=build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=300),
    )


async def _replay(server: AGUIServer, after: int) -> str:
    request = _factory().get(f"/agent/threads/t1/events/?after={after}", headers=_SSE)
    return await _drain(await _route(server, "thread_events")(request, thread_id="t1"))


_SSE = {"Accept": "text/event-stream"}


def _verify(cases: dict[str, Any], tmp_path: Path) -> dict[str, Any]:
    source, verdict = tmp_path / "cases.json", tmp_path / "verdict.json"
    source.write_text(json.dumps({"cases": cases}))
    subprocess.run(["node", "verify.mjs", str(source), str(verdict)], cwd=_HARNESS, check=True)
    return json.loads(verdict.read_text())


@pytest.mark.django_db(transaction=True)
async def test_a_replay_from_every_seq_passes_the_real_client(tmp_path: Path) -> None:
    run_store = DefaultRunStore()
    server = _server(*_scenario(), run_store)
    body = _with_client_tool(_body("r1"))
    request = _factory().post("/agent/", data=body, content_type="application/json")
    live = await _drain(await _route(server, "endpoint")(request))
    await _settled(run_store, request)
    log = await run_store.read("r1", request=request)
    row = await load_messages("t1")
    cases: dict[str, Any] = {"live": {"streams": [live], "messages": [_USER]}}
    for after in range(len(log) + 1):
        replay = await _replay(server, after)
        cases[f"fresh-{after}"] = {"streams": [replay], "messages": []}
        seen = "".join(f"data: {json.dumps(e.event)}\n\n" for e in log[:after])
        cases[f"reconnect-{after}"] = {"streams": [seen, replay], "messages": [_USER]}
        cases[f"row-{after}"] = {"streams": [replay], "messages": row}

    verdict = _verify(cases, tmp_path)

    results = verdict["results"]
    assert verdict["client"] == "1.0.4"
    assert {name: r.get("error") for name, r in results.items() if not r["ok"]} == {}
    expected = results["live"]["messages"]
    roles = [m["role"] for m in expected]
    assert roles == ["user", "reasoning", "reasoning", "assistant", "tool", "assistant"]
    for name, result in results.items():
        assert result["messages"] == expected, name


@pytest.mark.django_db(transaction=True)
async def test_a_signed_thought_and_a_failed_call_replay_from_every_seq_with_their_values(
    tmp_path: Path,
) -> None:
    tools, turns = FunctionToolset(), {"n": 0}

    @tools.tool_plain
    def lookup() -> str:
        """Look it up."""
        raise ToolFailed("no such city")

    async def stream_fn(messages: list, info: Any) -> Any:
        turns["n"] += 1
        yield {0: DeltaThinkingPart(content="a thought")}
        yield {0: DeltaThinkingPart(signature=f"signed-{turns['n']}")}
        if turns["n"] == 1:
            yield {1: DeltaToolCall(name="lookup", json_args="{}", tool_call_id="c1")}
        else:
            yield "Not found"

    run_store = DefaultRunStore()
    server = AGUIServer(
        ToolRegistry(),
        model=FunctionModel(stream_function=stream_fn),
        csrf_exempt=True,
        conversation_store=DefaultConversationStore(),
        run_store=run_store,
        toolsets=[tools],
        config=build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=300),
    )
    request = _factory().post("/agent/", data=_body("r1"), content_type="application/json")
    live = await _drain(await _route(server, "endpoint")(request))
    await _settled(run_store, request)
    log = await run_store.read("r1", request=request)
    cases: dict[str, Any] = {"live": {"streams": [live], "messages": [_USER]}}
    for after in range(len(log) + 1):
        cases[f"fresh-{after}"] = {"streams": [await _replay(server, after)], "messages": []}

    results = _verify(cases, tmp_path)["results"]

    expected = results["live"]["messages"]
    signed = [m["role"] for m in expected if "encryptedValue" in m]
    assert signed == ["reasoning", "tool", "reasoning"]
    for name, result in results.items():
        assert result["ok"], (name, result.get("error"))
        assert result["messages"] == expected, name


@pytest.mark.django_db(transaction=True)
async def test_a_replay_opened_mid_run_tails_it_to_the_end(tmp_path: Path) -> None:
    gate, run_store = _Gate(), DefaultRunStore()
    server = _server(ToolRegistry(), gate.model(), run_store)
    request = _factory().post("/agent/", data=_body("r1"), content_type="application/json")
    stream = await _started(await _route(server, "endpoint")(request))
    for _ in range(300):
        if len(await run_store.read("r1", request=request)) >= 2:
            break
        await asyncio.sleep(0.01)
    replays = [asyncio.ensure_future(_replay(server, after)) for after in (2, 99)]
    await asyncio.sleep(0.05)
    gate.release.set()
    async for _chunk in stream:
        pass

    cases = {f"midrun-{i}": {"streams": [await r], "messages": []} for i, r in enumerate(replays)}

    results = _verify(cases, tmp_path)["results"]

    for result in results.values():
        assert result["ok"], result.get("error")
        contents = [m.get("content") for m in result["messages"]]
        assert contents == ["hi", "partial answer and the rest"]


def _sse(events: list[dict[str, Any]]) -> str:
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events)


_STAMP = {"metadata": {"connector": {"id": "7", "name": "Linear"}}}


@pytest.mark.parametrize("stamp", [{}, _STAMP])
def test_a_subagents_replay_from_every_seq_passes_the_real_client(
    tmp_path: Path, stamp: dict[str, Any]
) -> None:
    run = [e | stamp if e["type"] == "TOOL_CALL_START" else e for e in SUBAGENT_RUN]
    log = log_of(run)
    cases: dict[str, Any] = {"live": {"streams": [_sse(run)], "messages": []}}
    for after in range(len(log) + 1):
        head, cut = replay_head(log, [], after=after)
        replay = _sse([*head, *(e.event for e in log[cut:])])
        cases[f"fresh-{after}"] = {"streams": [replay], "messages": []}
        cases[f"reconnect-{after}"] = {"streams": [_sse(run[:after]), replay]}

    results = _verify(cases, tmp_path)["results"]

    assert {name: r.get("error") for name, r in results.items() if not r["ok"]} == {}
    for name, result in results.items():
        assert result["messages"] == results["live"]["messages"], name
    calls = [c for m in results["live"]["messages"] for c in m.get("toolCalls", [])]
    assert [c.get("metadata") for c in calls] == [stamp.get("metadata")] * 3


@pytest.mark.parametrize("live_reattach", [True, False])
@pytest.mark.django_db(transaction=True)
async def test_a_reattach_mid_run_from_every_seq_passes_the_real_client(
    tmp_path: Path, live_reattach: bool
) -> None:
    steps, run_store = _Steps(), DefaultRunStore()
    config = build_ag_ui_config(
        heartbeat_seconds=0, run_timeout_seconds=300, live_reattach=live_reattach
    )
    server = AGUIServer(
        ToolRegistry(),
        model=steps.model(),
        csrf_exempt=True,
        conversation_store=DefaultConversationStore(),
        run_store=run_store,
        config=config,
    )
    request, stream = await _start(server)
    replays: list[asyncio.Future[str]] = []
    for gate in steps.gates[0]:
        logged = await _logged(run_store, request, 2)
        replays += [asyncio.ensure_future(_replay(server, a)) for a in range(logged + 2)]
        await asyncio.sleep(0.05)
        gate.set()
        await asyncio.sleep(0.05)
    async for _chunk in stream:
        pass
    cases = {"after": {"streams": [await _replay(server, 0)], "messages": []}}
    cases |= {f"midrun-{i}": {"streams": [await r], "messages": []} for i, r in enumerate(replays)}

    results = _verify(cases, tmp_path)["results"]

    assert {name: r.get("error") for name, r in results.items() if not r["ok"]} == {}
    for name, result in results.items():
        assert result["messages"] == results["after"]["messages"], name
    assert [m["role"] for m in results["after"]["messages"]] == ["user", "reasoning", "assistant"]


def _chart(message_id: str, points: list[int], **more: Any) -> dict[str, Any]:
    content = {"series": [{"name": "a", "points": points}]}
    return {
        "type": "ACTIVITY_SNAPSHOT",
        "messageId": message_id,
        "activityType": "chart",
        "content": content,
    } | more


def _patch(message_id: str, *ops: dict[str, Any], **more: Any) -> dict[str, Any]:
    event = {"type": "ACTIVITY_DELTA", "messageId": message_id, "activityType": "chart"}
    return event | {"patch": list(ops)} | more


def _op(kind: str, path: str, **more: Any) -> dict[str, Any]:
    return {"op": kind, "path": path} | more


def _begin() -> list[dict[str, Any]]:
    return [{"type": "RUN_STARTED", "threadId": "t1", "runId": "r1"}]


def _finish() -> list[dict[str, Any]]:
    return [{"type": "RUN_FINISHED", "threadId": "t1", "runId": "r1"}]


def _text(message_id: str, text: str) -> list[dict[str, Any]]:
    return [
        {"type": "TEXT_MESSAGE_START", "messageId": message_id, "role": "assistant"},
        {"type": "TEXT_MESSAGE_CONTENT", "messageId": message_id, "delta": text},
        {"type": "TEXT_MESSAGE_END", "messageId": message_id},
    ]


def _rewound(
    run: list[dict[str, Any]], replays: list[str], before: list[dict[str, Any]]
) -> dict[str, Any]:
    """A client that saw events 1 to k live, replaying from each ``after`` below k."""
    return {
        f"saw-{k}-after-{after}": {"streams": [_sse(run[:k]), replays[after]], "messages": before}
        for k in range(1, len(run) + 1)
        for after in range(k)
    }


def _every_cut(
    run: list[dict[str, Any]], stored: list[dict[str, Any]], tmp_path: Path
) -> list[dict[str, Any]]:
    log = log_of(run)
    live = {"streams": [_sse(run)], "messages": stored}
    cases: dict[str, Any] = {"live": live}
    for after in range(len(log) + 1):
        head, cut = replay_head(log, stored, after=after)
        replay = _sse([*head, *(e.event for e in log[cut:])])
        cases[f"fresh-{after}"] = {"streams": [replay], "messages": stored}
        cases[f"reconnect-{after}"] = {"streams": [_sse(run[:after]), replay], "messages": stored}

    results = _verify(cases, tmp_path)["results"]

    assert {name: r.get("error") for name, r in results.items() if not r["ok"]} == {}
    for name, result in results.items():
        assert result["messages"] == results["live"]["messages"], name
    return results["live"]["messages"]


def test_a_run_that_draws_and_redraws_activities_replays_from_every_seq(tmp_path: Path) -> None:
    surface = {"type": "ACTIVITY_SNAPSHOT", "messageId": "s1", "activityType": "a2ui-surface"}
    run = [
        *_begin(),
        _chart("c1", [1, 2]),
        *_text("m1", "Plotted"),
        _patch("c1", _op("replace", "/series/0/points", value=[3, 4]), metadata={"k": 1}),
        surface | {"content": {"v": 1}, "metadata": {"a": 1}},
        surface | {"content": {"v": 2}, "replace": False, "metadata": {"b": 2}},
        _patch("s1", _op("add", "/list", value=[]), _op("add", "/list/-", value=1)),
        _patch("s1", _op("add", "/list/0", value=0), _op("copy", "/first", **{"from": "/list/0"})),
        _patch("s1", _op("move", "/w", **{"from": "/v"}), _op("test", "/w", value=1)),
        _patch("s1", _op("remove", "/first"), _op("replace", "/list/1", value=9)),
        _patch("s1", _op("test", "/w", value=2), metadata={"c": 3}),
        _patch("s1", _op("remove", "/nowhere"), metadata={"d": 4}),
        _patch("nowhere", _op("add", "/x", value=1), metadata={"e": 5}),
        _patch("m1", _op("add", "/x", value=1), metadata={"f": 6}),
        surface | {"messageId": "m1", "content": {"v": 3}, "replace": False},
        _chart("c1", [5], activityType="chart2", metadata={"g": 7}),
        surface | {"messageId": "m1", "content": {"v": 4}, "metadata": {"h": 8}},
        *_finish(),
    ]

    messages = _every_cut(run, [], tmp_path)

    by_id = {m["id"]: m for m in messages}
    assert [m["id"] for m in messages] == ["c1", "m1", "s1"]
    assert by_id["c1"]["activityType"] == "chart2"
    assert by_id["c1"]["content"]["series"][0]["points"] == [5]
    assert by_id["c1"]["metadata"] == {"k": 1, "g": 7}
    assert by_id["s1"]["content"] == {"list": [0, 9], "w": 1}
    assert by_id["s1"]["metadata"] == {"a": 1, "b": 2, "c": 3, "d": 4}
    assert (by_id["m1"]["role"], by_id["m1"]["content"]) == ("activity", {"v": 4})


def test_an_activity_drawn_over_an_open_message_replays_from_every_seq(tmp_path: Path) -> None:
    start, *rest = _text("m1", "Plotted")
    run = [*_begin(), start, _chart("m1", [1]), *rest, *_finish()]

    (message,) = _every_cut(run, [], tmp_path)

    assert (message["role"], message["content"]["series"][0]["points"]) == ("activity", [1])


def _opened_call(call_id: str, parent: str) -> list[dict[str, Any]]:
    start = {"type": "TOOL_CALL_START", "toolCallId": call_id, "toolCallName": "f"}
    args = {"type": "TOOL_CALL_ARGS", "toolCallId": call_id, "delta": "{}"}
    return [
        start | {"parentMessageId": parent},
        args,
        {"type": "TOOL_CALL_END", **{"toolCallId": call_id}},
    ]


def test_a_message_started_under_the_id_of_an_activity_replays_from_every_seq(
    tmp_path: Path,
) -> None:
    run = [*_begin(), _chart("c1", [1]), *_text("c1", "hello"), *_finish()]

    (message,) = _every_cut(run, [], tmp_path)

    assert (message["role"], message["content"]["series"][0]["points"]) == ("activity", [1])


def test_a_tool_call_started_under_the_id_of_an_activity_replays_from_every_seq(
    tmp_path: Path,
) -> None:
    run = [*_begin(), _chart("c1", [1]), *_opened_call("k1", "c1"), *_finish()]

    activity, call = _every_cut(run, [], tmp_path)

    assert (activity["id"], activity["role"]) == ("c1", "activity")
    assert (call["id"], call["toolCalls"][0]["id"]) == ("k1", "k1")


def test_a_run_that_updates_stored_messages_replays_them_where_the_client_holds_them(
    tmp_path: Path,
) -> None:
    def chart(message_id: str, points: list[int], **more: Any) -> dict[str, Any]:
        return (
            {"id": message_id, "role": "activity", "activityType": "chart"}
            | {"content": {"series": [{"points": points}]}}
            | more
        )

    stored = [
        {"id": "u1", "role": "user", "content": "hi"},
        {"id": "a1", "role": "assistant", "content": "earlier"},
        chart("x1", [1], metadata={"s": 1}),
        chart("y1", [7]),
        chart("z1", [6]),
        {"id": "a2", "role": "assistant", "content": "later"},
    ]
    run = [
        *_begin(),
        _chart("x1", [2]),
        _patch("y1", _op("replace", "/series/0/points", value=[8]), metadata={"d": 1}),
        _chart("a1", [3], metadata={"c": 2}),
        _patch("a2", _op("add", "/x", value=1)),
        _chart("a2", [4], replace=False),
        *_text("m1", "done"),
        _chart("z1", [5], replace=False, metadata={"z": 3}),
        _patch("z1", _op("replace", "/series/0/points", value=[9])),
        *_finish(),
    ]

    messages = _every_cut(run, stored, tmp_path)

    assert [m["id"] for m in messages] == ["u1", "a1", "x1", "y1", "z1", "a2", "m1"]
    points = {
        m["id"]: m["content"]["series"][0]["points"] for m in messages if "series" in m["content"]
    }
    assert points == {"a1": [3], "x1": [2], "y1": [8], "z1": [9]}
    assert [m.get("metadata") for m in messages[1:5]] == [{"c": 2}, {"s": 1}, {"d": 1}, {"z": 3}]
    assert messages[5] == stored[5]


def _enqueuing_server(
    run_store: DefaultRunStore, conversations: DefaultConversationStore
) -> AGUIServer:
    tools = FunctionToolset()

    @tools.tool
    def note(ctx: RunContext[Any]) -> ToolReturn:
        """Leave a note for the next turn."""
        ctx.enqueue("a note from the tool")
        return ToolReturn(return_value="noted")

    turns = {"n": 0}

    async def stream_fn(messages: list, info: Any) -> Any:
        turns["n"] += 1
        if turns["n"] % 2:
            yield "Noting that"
            yield {1: DeltaToolCall(name="note", json_args="{}", tool_call_id=f"n{turns['n']}")}
        else:
            yield "Noted"

    return AGUIServer(
        ToolRegistry(),
        model=FunctionModel(stream_function=stream_fn),
        csrf_exempt=True,
        conversation_store=conversations,
        run_store=run_store,
        toolsets=[tools],
        config=build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=300),
    )


@pytest.mark.parametrize("runs", [1, 2])
@pytest.mark.django_db(transaction=True)
async def test_a_finished_run_that_enqueued_replays_from_every_seq_as_it_streamed(
    tmp_path: Path, runs: int
) -> None:
    run_store = DefaultRunStore()
    conversations = DefaultConversationStore()
    server = _enqueuing_server(run_store, conversations)
    held: list[dict[str, Any]] = []
    for number in range(1, runs + 1):
        prompt = {"id": f"u-r{number}", "role": "user", "content": "hi"}
        posted = json.loads(_body(f"r{number}")) | {"messages": [*held, prompt]}
        request = _factory().post("/agent/", data=posted, content_type="application/json")
        live = await _drain(await _route(server, "endpoint")(request))
        await _settled(run_store, request)
        log = await run_store.read(f"r{number}", request=request)
        row = await load_messages("t1")
        cases: dict[str, Any] = {"live": {"streams": [live], "messages": [*held, prompt]}}
        for after in range(len(log) + 1):
            replay = await _replay(server, after)
            seen = "".join(f"data: {json.dumps(e.event)}\n\n" for e in log[:after])
            cases[f"fresh-{after}"] = {"streams": [replay], "messages": held}
            cases[f"empty-{after}"] = {"streams": [replay], "messages": []}
            cases[f"row-{after}"] = {"streams": [replay], "messages": row}
            cases[f"reconnect-{after}"] = {"streams": [seen, replay], "messages": [*held, prompt]}

        (tmp_path / f"run-{number}").mkdir()
        results = _verify(cases, tmp_path / f"run-{number}")["results"]

        assert {name: r.get("error") for name, r in results.items() if not r["ok"]} == {}
        held = results["live"]["messages"]
        for name, result in results.items():
            assert result["messages"] == held, (number, name)
    assert [m["role"] for m in held] == [
        "user",
        "assistant",
        "tool",
        "activity",
        "assistant",
    ] * runs


def _after_the_run(
    run: list[dict[str, Any]], before: list[dict[str, Any]], fresh: list[dict[str, Any]], path: Path
) -> list[dict[str, Any]]:
    live = _verify({"live": {"streams": [_sse(run)], "messages": before}}, path)
    stored = live["results"]["live"]["messages"]
    log = log_of(run)
    cases: dict[str, Any] = {}
    for after in range(len(log) + 1):
        head, cut = replay_head(log, stored, after=after)
        replay = _sse([*head, *(e.event for e in log[cut:])])
        cases[f"fresh-{after}"] = {"streams": [replay], "messages": fresh}
        cases[f"row-{after}"] = {"streams": [replay], "messages": stored}
        cases[f"reconnect-{after}"] = {"streams": [_sse(run[:after]), replay], "messages": before}

    results = _verify(cases, path)["results"]

    assert {name: r.get("error") for name, r in results.items() if not r["ok"]} == {}
    for name, result in results.items():
        assert result["messages"] == stored, name
    return stored


_THREAD = [
    {"id": "u0", "role": "user", "content": "before"},
    {"id": "e1", "role": "activity", "activityType": "chart", "content": {"series": []}},
]
_NEW = {"id": "u1", "role": "user", "content": "now"}
_CALL = {
    "id": "a1",
    "role": "assistant",
    "toolCalls": [{"id": "k1", "type": "function", "function": {"name": "ask", "arguments": "{}"}}],
}
_ANSWER = {"id": "t1", "role": "tool", "toolCallId": "k1", "content": "yes"}


@pytest.mark.parametrize(
    ("echoed", "before", "fresh"),
    [
        ([_NEW], [*_THREAD, _NEW], _THREAD),
        ([], [*_THREAD, _NEW], [*_THREAD, _NEW]),
        ([*_THREAD, _NEW], [*_THREAD, _NEW], _THREAD),
        ([_NEW], [*_THREAD, _NEW], []),
        ([_ANSWER], [*_THREAD, _CALL, _ANSWER], [*_THREAD, _CALL]),
        ([], [*_THREAD, _CALL, _ANSWER], [*_THREAD, _CALL, _ANSWER]),
    ],
    ids=[
        "new turn",
        "nothing",
        "whole thread",
        "new turn, empty client",
        "resumed",
        "resumed with nothing",
    ],
)
def test_a_finished_runs_own_activity_replays_from_every_seq_whatever_it_echoed(
    tmp_path: Path, echoed: list[dict[str, Any]], before: list[dict[str, Any]], fresh: list[Any]
) -> None:
    sent = {"threadId": "t1", "runId": "r1", "messages": echoed, "tools": [], "context": []}
    started = {**_begin()[0], "input": sent}
    run = [
        started,
        *_text("m1", "Plotted"),
        _chart("c1", [1, 2]),
        _chart("e1", [5], replace=False, metadata={"k": 1}),
        _patch("c1", _op("replace", "/series/0/points", value=[3])),
        *_text("m2", "done"),
        *_finish(),
    ]

    messages = _after_the_run(run, before, fresh, tmp_path)

    assert [m["id"] for m in messages][-3:] == ["m1", "c1", "m2"]
    assert messages[1]["id"] == "e1"
    assert messages[1]["metadata"] == {"k": 1}


async def _tool_events(events: list[Any], tmp_path: Path) -> list[dict[str, Any]]:
    tools = FunctionToolset()

    @tools.tool_plain
    def emit() -> ToolReturn:
        """Send these events."""
        return ToolReturn(return_value="ok", metadata=events)

    turns = {"n": 0}

    async def stream_fn(messages: list, info: Any) -> Any:
        turns["n"] += 1
        if turns["n"] == 1:
            yield "Sending"
            yield {1: DeltaToolCall(name="emit", json_args="{}", tool_call_id="k1")}
        else:
            yield "done"

    run_store = DefaultRunStore()
    server = AGUIServer(
        ToolRegistry(),
        model=FunctionModel(stream_function=stream_fn),
        csrf_exempt=True,
        conversation_store=NullConversationStore(),
        run_store=run_store,
        toolsets=[tools],
        config=build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=300),
    )
    request = _factory().post("/agent/", data=_body("r1"), content_type="application/json")
    live = await _drain(await _route(server, "endpoint")(request))
    await _settled(run_store, request)
    return await _with_no_row(server, run_store, request, live, tmp_path)


async def _with_no_row(
    server: AGUIServer, run_store: DefaultRunStore, request: Any, live: str, tmp_path: Path
) -> list[dict[str, Any]]:
    log = await run_store.read("r1", request=request)
    run, cases = [e.event for e in log], {"live": {"streams": [live], "messages": [_USER]}}
    replays = [await _replay(server, after) for after in range(len(log) + 1)]
    for after, replay in enumerate(replays):
        cases[f"fresh-{after}"] = {"streams": [replay], "messages": []}
        cases[f"reconnect-{after}"] = {"streams": [_sse(run[:after]), replay], "messages": [_USER]}
    cases |= _rewound(run, replays, [_USER])

    results = _verify(cases, tmp_path)["results"]

    assert {name: r.get("error") for name, r in results.items() if not r["ok"]} == {}
    for name, result in results.items():
        assert result["messages"] == results["live"]["messages"], name
    return results["live"]["messages"]


@pytest.mark.django_db(transaction=True)
async def test_metadata_a_host_tool_puts_on_a_message_replays_from_every_seq(
    tmp_path: Path,
) -> None:
    events = [
        ReasoningMessageStartEvent(message_id="r1", metadata={"s": 1}),
        ReasoningMessageContentEvent(message_id="r1", delta="thinking"),
        ReasoningMessageEndEvent(message_id="r1", metadata={"e": 1}),
        TextMessageStartEvent(message_id="m1", name="Importer", metadata={"start": 1}),
        TextMessageContentEvent(message_id="m1", delta="hello"),
        TextMessageEndEvent(message_id="m1", metadata={"end": 2}),
    ]

    messages = await _tool_events(events, tmp_path)

    by_id = {m["id"]: m for m in messages}
    assert by_id["r1"]["metadata"] == {"s": 1, "e": 1, SENT_BY_TOOL_FIELD: True}
    assert by_id["m1"]["metadata"] == {"start": 1, "end": 2, SENT_BY_TOOL_FIELD: True}
    assert by_id["m1"]["name"] == "Importer"


@pytest.mark.django_db(transaction=True)
async def test_reasoning_seen_live_is_not_doubled_by_a_replay_before_any_row_is_saved(
    tmp_path: Path,
) -> None:
    run_store, (registry, model) = DefaultRunStore(), _scenario()
    server = AGUIServer(
        registry,
        model=model,
        csrf_exempt=True,
        conversation_store=NullConversationStore(),
        run_store=run_store,
        config=build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=300),
    )
    body = _with_client_tool(_body("r1"))
    request = _factory().post("/agent/", data=body, content_type="application/json")
    live = await _drain(await _route(server, "endpoint")(request))
    await _settled(run_store, request)

    messages = await _with_no_row(server, run_store, request, live, tmp_path)

    thoughts = [m["content"] for m in messages if m["role"] == "reasoning"]
    assert thoughts == ["which city", " is meant"]


@pytest.mark.django_db(transaction=True)
async def test_reasoning_a_host_tool_sent_is_not_doubled_by_a_replay_before_any_row_is_saved(
    tmp_path: Path,
) -> None:
    messages = await _tool_events(thought(), tmp_path)

    assert [m["role"] for m in messages] == ["user", "assistant", "tool", "reasoning", "assistant"]


@pytest.mark.parametrize("events", [said(), thought()], ids=["text", "reasoning"])
@pytest.mark.django_db(transaction=True)
async def test_a_stored_run_a_tool_spoke_in_replays_no_message_twice(
    events: list[Any], tmp_path: Path
) -> None:
    tools = FunctionToolset()

    @tools.tool_plain
    def emit() -> ToolReturn:
        """Send these events."""
        return ToolReturn(return_value="ok", metadata=events)

    async def stream_fn(messages: list, info: Any) -> Any:
        yield {0: DeltaThinkingPart(content=f"thought {len(messages)}")}
        yield f"reply {len(messages)}"
        if len(messages) == 1:
            yield {1: DeltaToolCall(name="emit", json_args="{}", tool_call_id="k1")}

    run_store = DefaultRunStore()
    server = AGUIServer(
        ToolRegistry(),
        model=FunctionModel(stream_function=stream_fn),
        csrf_exempt=True,
        conversation_store=DefaultConversationStore(),
        run_store=run_store,
        toolsets=[tools],
        config=build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=300),
    )
    request = _factory().post("/agent/", data=_body("r1"), content_type="application/json")
    live = await _drain(await _route(server, "endpoint")(request))
    await _settled(run_store, request)
    row = await load_messages("t1")
    cases: dict[str, Any] = {"live": {"streams": [live], "messages": [_USER]}}
    for after in range(len(await run_store.read("r1", request=request)) + 1):
        replay = await _replay(server, after)
        cases[f"fresh-{after}"] = {"streams": [replay], "messages": []}
        cases[f"row-{after}"] = {"streams": [replay], "messages": row}

    results = _verify(cases, tmp_path)["results"]

    expected = results["live"]["messages"]
    assert len(expected) == 7
    assert [m["id"] for m in row] == [m["id"] for m in expected]
    for name, result in results.items():
        assert result["ok"], (name, result.get("error"))
        assert result["messages"] == expected, name


class _ResultsLogged(DefaultRunStore):
    """A run store a tool can wait on until another call's result is in the log."""

    def __init__(self) -> None:
        super().__init__()
        self.logged: defaultdict[str, asyncio.Event] = defaultdict(asyncio.Event)

    async def append(self, run_id: str, events: list[Any], *, request: Any) -> int | None:
        appended = await super().append(run_id, events, request=request)
        for event in events:
            if event["type"] == "TOOL_CALL_RESULT":
                self.logged[event["toolCallId"]].set()
        return appended


async def _thread_whose_model_never_thinks(
    tmp_path: Path, events: list[Any], tool_first: bool = False, finishes_first: str = "find"
) -> dict[str, list[dict[str, Any]]]:
    """The model calls `find`, then `emit`, at once; `finishes_first` names the one to finish."""
    tools, run_store = FunctionToolset(), _ResultsLogged()

    async def after_the_other(tool: str) -> None:
        if tool != finishes_first:
            other = {"find": "k1", "emit": "k2"}[finishes_first]
            await asyncio.wait_for(run_store.logged[other].wait(), timeout=30)

    @tools.tool_plain
    async def emit() -> ToolReturn:
        """Send these events."""
        await after_the_other("emit")
        return ToolReturn(return_value="ok", metadata=events)

    @tools.tool_plain
    async def find(what: str) -> str:
        """Find it."""
        await after_the_other("find")
        return f"found {what}"

    async def stream_fn(messages: list, info: Any) -> Any:
        if len(messages) > 1:
            yield "done"
            return
        if not tool_first:
            yield "Sending"
        yield {1: DeltaToolCall(name="find", json_args='{"what":', tool_call_id="k1")}
        yield {1: DeltaToolCall(json_args=' "it"}')}
        yield {2: DeltaToolCall(name="emit", json_args="{}", tool_call_id="k2")}

    server = AGUIServer(
        ToolRegistry(),
        model=FunctionModel(stream_function=stream_fn),
        csrf_exempt=True,
        conversation_store=DefaultConversationStore(),
        run_store=run_store,
        toolsets=[tools],
        config=build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=300),
    )
    request = _factory().post("/agent/", data=_body("r1"), content_type="application/json")
    live = await _drain(await _route(server, "endpoint")(request))
    await _settled(run_store, request)
    row = await load_messages("t1")
    log = await run_store.read("r1", request=request)
    cases: dict[str, Any] = {"live": {"streams": [live], "messages": [_USER]}}
    for after in range(len(log) + 1):
        replay = await _replay(server, after)
        cases[f"fresh-{after}"] = {"streams": [replay], "messages": []}
        cases[f"row-{after}"] = {"streams": [replay], "messages": row}
        seen = _sse([e.event for e in log[:after]])
        cases[f"reconnect-{after}"] = {"streams": [seen, replay], "messages": [_USER]}

    results = _verify(cases, tmp_path)["results"]

    assert {name: r.get("error") for name, r in results.items() if not r["ok"]} == {}
    return {name: r["messages"] for name, r in results.items()}


@pytest.mark.parametrize("tool_first", [False, True], ids=["text first", "call first"])
@pytest.mark.django_db(transaction=True)
async def test_reasoning_only_a_host_tool_sends_replays_once_to_a_client_holding_the_row(
    tmp_path: Path, tool_first: bool
) -> None:
    held = await _thread_whose_model_never_thinks(tmp_path, thought(), tool_first)

    assert [name for name, messages in held.items() if messages != held["live"]] == []
    roles = [m["role"] for m in held["live"]]
    assert roles == ["user", "assistant", "tool", "tool", "reasoning", "assistant"]
    assert [m["toolCallId"] for m in held["live"] if m["role"] == "tool"] == ["k1", "k2"]


@pytest.mark.parametrize("tool_first", [False, True], ids=["text first", "call first"])
@pytest.mark.django_db(transaction=True)
async def test_a_client_holding_the_row_keeps_two_results_in_call_order_when_the_second_ran_first(
    tmp_path: Path, tool_first: bool
) -> None:
    held = await _thread_whose_model_never_thinks(tmp_path, thought(), tool_first, "emit")

    live = held["live"]
    roles = [m["role"] for m in live]
    assert roles == ["user", "assistant", "tool", "tool", "reasoning", "assistant"]
    assert [m["toolCallId"] for m in live if m["role"] == "tool"] == ["k2", "k1"]
    called = [*live[:2], live[3], live[2], *live[4:]]
    stored = {name: messages for name, messages in held.items() if messages != live}
    assert [name for name, messages in stored.items() if messages != called] == []
    # Only a replay opened past both results leaves them as the row has them, up to the log's end.
    cuts = sorted(int(name.removeprefix("row-")) for name in stored)
    rows = sum(name.startswith("row-") for name in held)
    assert cuts and cuts == list(range(cuts[0], rows))


@pytest.mark.django_db(transaction=True)
async def test_an_activity_the_stored_row_lacks_reaches_a_client_holding_that_row_once(
    tmp_path: Path,
) -> None:
    content = {"points": [1]}
    chart = ActivitySnapshotEvent(message_id="c1", activity_type="chart", content=content)

    held = await _thread_whose_model_never_thinks(tmp_path, [chart, *thought()])

    rows = {name: messages for name, messages in held.items() if name.startswith("row-")}
    others = {name: messages for name, messages in held.items() if name not in rows}
    assert [name for name, messages in others.items() if messages != held["live"]] == []
    expected = sorted(held["live"], key=lambda m: m["id"])
    for name, messages in rows.items():
        assert sorted(messages, key=lambda m: m["id"]) == expected, name


def _reasoning(message_id: str, text: str) -> list[dict[str, Any]]:
    return [
        {"type": "REASONING_START", "messageId": message_id},
        {"type": "REASONING_MESSAGE_START", "messageId": message_id, "role": "reasoning"},
        {"type": "REASONING_MESSAGE_CONTENT", "messageId": message_id, "delta": text},
        {"type": "REASONING_MESSAGE_END", "messageId": message_id},
        {"type": "REASONING_END", "messageId": message_id},
    ]


def _called(call_id: str, args: list[str], **start: Any) -> list[dict[str, Any]]:
    result = {"messageId": f"{call_id}-result", "toolCallId": call_id, "content": "ok"}
    return [
        {"type": "TOOL_CALL_START", "toolCallId": call_id, "toolCallName": "ask", **start},
        *({"type": "TOOL_CALL_ARGS", "toolCallId": call_id, "delta": delta} for delta in args),
        {"type": "TOOL_CALL_END", "toolCallId": call_id},
        {"type": "TOOL_CALL_RESULT", **result},
    ]


_BEFORE_REASONING = [
    [],
    _text("m1", "Let me see"),
    [*_called("k1", ['{"q":', ' "x"}']), *_text("m1", "Asked")],
    [*_text("m1", "Two"), *_called("k1", ["{}"], parentMessageId="m1"), *_called("k2", [])],
    [*_called("k1", ["{}"]), _chart("c1", [1]), _chart("c1", [2]), *_text("m1", "Plotted")],
    [_chart("c1", [1]), _patch("c1", _op("replace", "/series/0/points", value=[3]))],
    [_chart("c1", [1], replace=False), *_text("m1", "Plotted"), _chart("c1", [2])],
    [*_called("k1", ["{}"]), _chart("c1", [1], replace=False), *_text("m1", "Plotted")],
    [*_text("m1", "Wait"), _chart("m1", [1]), *_text("m2", "Drawn over")],
    [*_reasoning("g1", "gone"), _chart("g1", [1]), *_text("m1", "Drawn over a thought")],
]
_BEFORE_IDS = [
    "nothing",
    "text",
    "call with no parent",
    "calls",
    "activity",
    "patched activity",
    "activity that replaces nothing",
    "activity that replaces nothing after a call",
    "activity over text",
    "activity over reasoning",
]


@pytest.mark.parametrize("before_reasoning", _BEFORE_REASONING, ids=_BEFORE_IDS)
def test_a_client_holding_a_run_that_reasoned_late_replays_it_as_it_streamed(
    tmp_path: Path, before_reasoning: list[dict[str, Any]]
) -> None:
    question = [{"id": "u1", "role": "user", "content": "now"}]
    late = [*_reasoning("r1", "a thought"), *_text("m8", "so"), *_reasoning("r2", "another")]
    run = [*_begin(), *before_reasoning, *late, _chart("c9", [9]), *_text("m9", "Done"), *_finish()]

    messages = _after_the_run(run, question, [], tmp_path)

    assert [m["content"] for m in messages if m["role"] == "reasoning"] == ["a thought", "another"]


def _answered(call_id: str) -> dict[str, Any]:
    result = {"messageId": f"{call_id}-result", "toolCallId": call_id, "content": "ok"}
    return {"type": "TOOL_CALL_RESULT", **result}


_ASKED_BEFORE = {
    "id": "a0",
    "role": "assistant",
    "toolCalls": [{**_CALL["toolCalls"][0], "id": "k0"}],
}


@pytest.mark.parametrize(
    "stored", [[], [_THREAD[0], _ASKED_BEFORE]], ids=["no row", "earlier turns"]
)
@pytest.mark.parametrize(
    "before_reasoning",
    [*_BEFORE_REASONING, [_answered("k0"), *_text("m1", "Asked")], [_answered("lost")]],
    ids=[*_BEFORE_IDS, "answer to an earlier call", "answer to no call"],
)
def test_a_client_that_saw_part_of_an_unsaved_run_rewinds_to_any_seq_and_holds_it_once(
    tmp_path: Path, before_reasoning: list[dict[str, Any]], stored: list[dict[str, Any]]
) -> None:
    sent = {"threadId": "t1", "runId": "r1", "messages": [_NEW], "tools": [], "context": []}
    late = [*_reasoning("r1", "a thought"), *_text("m8", "so"), *_reasoning("r2", "another")]
    run = [*_begin(), *before_reasoning, *late, *_text("m9", "Done"), *_finish()]
    log, held = log_of([{**run[0], "input": sent}, *run[1:]]), [*stored, _NEW]
    replays = []
    for after in range(len(log) + 1):
        head, cut = replay_head(log, stored, after=after)
        replays.append(_sse([*head, *(e.event for e in log[cut:])]))
    cases = {"live": {"streams": [_sse(run)], "messages": held}} | _rewound(run, replays, held)
    cases |= {f"empty-{i}": {"streams": [r], "messages": []} for i, r in enumerate(replays)}

    results = _verify(cases, tmp_path)["results"]

    assert {name: r.get("error") for name, r in results.items() if not r["ok"]} == {}
    live = results["live"]["messages"]
    assert [name for name, r in results.items() if r["messages"] != live] == []
    assert [m["content"] for m in live if m["role"] == "reasoning"] == ["a thought", "another"]


@pytest.mark.parametrize("more", [{}, {"replace": False}], ids=["replaces", "merges"])
def test_an_activity_seen_live_with_no_row_is_held_once_and_patched_once(
    tmp_path: Path, more: dict[str, Any]
) -> None:
    patch = _patch("c1", _op("add", "/series/0/points/-", value=2))
    run = [*_begin(), *_text("m1", "Plotted"), _chart("c1", [1], **more), patch, *_finish()]
    log = log_of(run)
    cases = {}
    for after in range(run.index(patch) - 1):
        head, cut = replay_head(log, [], after=after)
        replay = _sse([*head, *(e.event for e in log[cut:])])
        cases[str(after)] = {"streams": [_sse(run), replay], "messages": [_NEW]}

    results = _verify(cases, tmp_path)["results"]

    for after, result in results.items():
        assert [m["id"] for m in result["messages"] if m["role"] == "activity"] == ["c1"], after
        chart = next(m for m in result["messages"] if m["id"] == "c1")
        assert chart["content"]["series"][0]["points"] == [1, 2], after


def test_a_run_that_drew_the_threads_first_activity_replays_it_in_its_place(tmp_path: Path) -> None:
    question = [{"id": "u1", "role": "user", "content": "now"}]
    run = [*_begin(), *_text("m1", "Plotted"), _chart("c1", [1]), *_text("m2", "Done"), *_finish()]

    messages = _after_the_run(run, question, [], tmp_path)

    assert [m["id"] for m in messages] == ["u1", "m1", "c1", "m2"]


def test_a_chart_of_an_earlier_turn_the_row_lacks_stays_with_the_client_that_holds_it(
    tmp_path: Path,
) -> None:
    earlier = {"id": "c0", "role": "activity", "activityType": "chart", "content": {"points": [0]}}
    users = [{"id": f"u{n}", "role": "user", "content": "hi"} for n in (0, 1)]
    note = _chart("n1", [1], activityType="note")
    run = [*_begin(), *_reasoning("r1", "hm"), *_text("m1", "Noted"), note, *_finish()]
    held = [users[0], earlier, users[1]]
    live = {"live": {"streams": [_sse(run)], "messages": held}}
    expected = _verify(live, tmp_path)["results"]["live"]["messages"]
    log, row = log_of(run), [m for m in expected if m["id"] != "c0"]
    cases = {}
    for after in range(run.index(note) + 1):
        head, cut = replay_head(log, row, after=after)
        replay = _sse([*head, *(e.event for e in log[cut:])])
        cases[str(after)] = {"streams": [replay], "messages": expected}

    results = _verify(cases, tmp_path)["results"]

    assert [m["id"] for m in expected] == ["u0", "c0", "u1", "r1", "m1", "n1"]
    for after, result in results.items():
        assert result["messages"] == expected, after


def _seen_then_rewound(run: list[dict[str, Any]], tmp_path: Path) -> dict[str, Any]:
    """The live client's messages, and each client that saw part of ``run`` and rewound."""
    log = log_of(run)
    replays = []
    for after in range(len(log) + 1):
        head, cut = replay_head(log, [], after=after)
        replays.append(_sse([*head, *(e.event for e in log[cut:])]))
    cases = {"live": {"streams": [_sse(run)], "messages": []}} | _rewound(run, replays, [])
    cases |= {f"fresh-{i}": {"streams": [r], "messages": []} for i, r in enumerate(replays)}
    results = _verify(cases, tmp_path)["results"]
    assert {name: r.get("error") for name, r in results.items() if not r["ok"]} == {}
    live = results["live"]["messages"]
    return {"live": live, "wrong": [name for name, r in results.items() if r["messages"] != live]}


def test_a_chart_seen_live_and_replayed_from_before_it_stays_after_the_text_it_followed(
    tmp_path: Path,
) -> None:
    run = [*_begin(), *_text("m1", "Plotted"), _chart("c1", [1]), *_text("m2", "Done"), *_finish()]

    held = _seen_then_rewound(run, tmp_path)

    assert [m["id"] for m in held["live"]] == ["m1", "c1", "m2"]
    assert held["wrong"] == []


def test_a_resumed_call_of_an_earlier_turn_keeps_the_chart_after_the_text_it_followed(
    tmp_path: Path,
) -> None:
    stored = [_THREAD[0], _ASKED_BEFORE]
    run = [*_begin(), _answered("k0"), *_text("m1", "Plotted"), _chart("c1", [1]), *_finish()]
    log = log_of(run)
    replays = []
    for after in range(len(log) + 1):
        head, cut = replay_head(log, stored, after=after)
        replays.append(_sse([*head, *(e.event for e in log[cut:])]))
    cases = {"live": {"streams": [_sse(run)], "messages": stored}} | _rewound(run, replays, stored)
    cases |= {f"fresh-{i}": {"streams": [r], "messages": stored} for i, r in enumerate(replays)}

    results = _verify(cases, tmp_path)["results"]

    live = results["live"]["messages"]
    assert [m["id"] for m in live] == ["u0", "a0", "k0-result", "m1", "c1"]
    assert [name for name, r in results.items() if r["messages"] != live] == []


def test_a_late_tool_result_replays_next_to_its_call_not_past_a_thought(tmp_path: Path) -> None:
    asked = [e for e in _called("k1", ["{}"]) if e["type"] != "TOOL_CALL_RESULT"]
    thought_first = [*asked, *_reasoning("g1", "hm"), _answered("k1"), *_text("m1", "Done")]
    run = [*_begin(), *thought_first, *_finish()]

    held = _seen_then_rewound(run, tmp_path)

    assert [m["id"] for m in held["live"]] == ["k1", "k1-result", "g1", "m1"]
    assert held["wrong"] == []


def test_a_call_answered_twice_replays_its_second_answer_after_its_first(tmp_path: Path) -> None:
    again = _answered("k1") | {"messageId": "k1-again", "content": "again"}
    run = [*_begin(), *_called("k1", ["{}"]), *_reasoning("g1", "hm"), again, *_finish()]

    held = _seen_then_rewound(run, tmp_path)

    assert [m["id"] for m in held["live"]] == ["k1", "k1-result", "k1-again", "g1"]
    assert held["wrong"] == []


@pytest.mark.parametrize("more", [{}, {"replace": False}], ids=["replaces", "merges"])
def test_a_run_that_draws_a_chart_keeps_an_earlier_turns_chart_the_row_lacks(
    tmp_path: Path, more: dict[str, Any]
) -> None:
    earlier = {"id": "c0", "role": "activity", "activityType": "chart", "content": {"points": [0]}}
    users = [{"id": f"u{n}", "role": "user", "content": "hi"} for n in (0, 1)]
    run = [*_begin(), *_text("m1", "Plotted"), _chart("c1", [1], **more), *_finish()]
    live = {"live": {"streams": [_sse(run)], "messages": [users[0], earlier, users[1]]}}
    expected = _verify(live, tmp_path)["results"]["live"]["messages"]
    log, row = log_of(run), users
    cases = {}
    for after in range(run.index(run[-1])):
        head, cut = replay_head(log, row, after=after)
        replay = _sse([*head, *(e.event for e in log[cut:])])
        cases[str(after)] = {"streams": [replay], "messages": expected}

    results = _verify(cases, tmp_path)["results"]

    assert [m["id"] for m in expected] == ["u0", "c0", "u1", "m1", "c1"]
    assert [after for after, r in results.items() if r["messages"] != expected] == []


def test_a_call_answered_twice_before_a_thought_replays_both_answers_from_every_seq(
    tmp_path: Path,
) -> None:
    again = _answered("k1") | {"messageId": "k1-again", "content": "again"}
    asked = [e for e in _called("k1", ["{}"]) if e["type"] != "TOOL_CALL_RESULT"]
    run = [*_begin(), *asked, _chart("c1", [1]), _answered("k1"), again, *_reasoning("g1", "hm")]

    messages = _every_cut([*run, *_finish()], [], tmp_path)

    assert [m["id"] for m in messages] == ["k1", "c1", "k1-result", "k1-again", "g1"]


def test_a_resumed_call_answered_then_drawn_keeps_its_result_before_the_drawing(
    tmp_path: Path,
) -> None:
    run = [*_begin(), _answered("k0"), _chart("c1", [1]), *_finish()]

    assert _every_cut(run, [_THREAD[0], _ASKED_BEFORE], tmp_path)


def test_a_late_result_past_a_thought_and_then_a_drawing_stays_next_to_its_call(
    tmp_path: Path,
) -> None:
    asked = [e for e in _called("k1", ["{}"]) if e["type"] != "TOOL_CALL_RESULT"]
    chips = {"type": "ACTIVITY_SNAPSHOT", "messageId": "s1", "activityType": "suggestions"}
    chips |= {"content": {"prompts": ["more"]}}
    run = [*_begin(), *asked, *_reasoning("g1", "hm"), _answered("k1"), chips, *_finish()]

    assert _every_cut(run, [], tmp_path)


def test_results_to_a_call_nothing_holds_replay_after_the_answers_before_them(
    tmp_path: Path,
) -> None:
    lost = [_answered("lost") | {"messageId": f"lost-{n}"} for n in (1, 2)]
    asked = [*_called("k1", ["{}"]), *_called("k2", ["{}"]), *lost, _chart("c1", [1])]
    run = [*_begin(), *asked, *_reasoning("g1", "hm"), *_finish()]

    assert _every_cut(run, [], tmp_path)


@pytest.mark.parametrize("drawn_at", [3, 1], ids=["after the call ends", "while it is open"])
def test_a_result_to_a_call_a_drawing_erased_replays_where_its_event_put_it(
    tmp_path: Path, drawn_at: int
) -> None:
    asked = [e for e in _called("k1", ["{}"], parentMessageId="m1") if "RESULT" not in e["type"]]
    asked.insert(drawn_at, _chart("m1", [1]))
    drawn = [*_text("m1", "Plotting"), *asked, *_text("m2", "Done")]
    run = [*_begin(), *drawn, _answered("k1"), *_reasoning("g1", "hm")]

    held = _seen_then_rewound([*run, *_finish()], tmp_path)

    assert [m["id"] for m in held["live"]] == ["m1", "m2", "k1-result", "g1"]
    assert held["wrong"] == []


def test_an_answer_to_a_call_two_earlier_messages_hold_is_left_to_its_event(
    tmp_path: Path,
) -> None:
    answered = {"id": "k0-result", "role": "tool", "toolCallId": "k0", "content": "ok"}
    stored = [_THREAD[0], _ASKED_BEFORE, {**_ASKED_BEFORE, "id": "a1"}, answered]
    later = _answered("k0") | {"messageId": "k0-later"}
    run = [*_begin(), later, _chart("c1", [1]), *_reasoning("g1", "hm"), *_finish()]
    log = log_of(run)

    held = _every_cut(run, stored, tmp_path)

    assert [m["id"] for m in held] == ["u0", "a0", "k0-later", "a1", "k0-result", "c1", "g1"]
    head, _ = replay_head(log, stored, after=1)
    assert "k0-later" not in [m["id"] for m in head[1]["messages"]]


def test_a_late_result_past_a_drawing_replays_after_the_drawing(tmp_path: Path) -> None:
    asked = [e for e in _called("k1", ["{}"]) if e["type"] != "TOOL_CALL_RESULT"]
    run = [*_begin(), *asked, _chart("c1", [1]), _answered("k1"), *_reasoning("g1", "hm")]

    held = _seen_then_rewound([*run, *_finish()], tmp_path)

    assert [m["id"] for m in held["live"]] == ["k1", "c1", "k1-result", "g1"]
    assert held["wrong"] == []


@pytest.mark.parametrize("then", ["draws", "thinks"])
def test_a_result_past_a_text_drawn_over_replays_before_the_next_drawing(
    tmp_path: Path, then: str
) -> None:
    asked = [e for e in _called("k1", ["{}"]) if e["type"] != "TOOL_CALL_RESULT"]
    drawn = [*asked, *_text("m2", "Plotting"), _chart("m2", [2]), _answered("k1")]
    drawn.append(_chart("c3", [3]))
    drawing = [*_called("k4", ["{}"]), _chart("c5", [5])]
    after = drawing if then == "draws" else _reasoning("g4", "hm")
    run = [*_begin(), *drawn, *after, *_finish()]

    held = _every_cut(run, [], tmp_path)

    assert [m["id"] for m in held][:4] == ["k1", "m2", "k1-result", "c3"]


def _asked(call_id: str, **start: Any) -> list[dict[str, Any]]:
    return [e for e in _called(call_id, ["{}"], **start) if e["type"] != "TOOL_CALL_RESULT"]


@pytest.mark.parametrize("open_", [False, True], ids=["closed call", "open call"])
def test_a_message_drawn_over_then_merged_into_replays_its_call_from_every_seq(
    tmp_path: Path, open_: bool
) -> None:
    start, args, end = _asked("k1", parentMessageId="m2")
    drawn = [_chart("m2", [1]), _chart("m2", [2], replace=False)]
    asked = [start, args, *drawn, end] if open_ else [start, args, end, *drawn]
    run = [*_begin(), *_text("m2", "Plotting"), *asked, _answered("k1")]

    held = _every_cut([*run, *_reasoning("g1", "hm"), *_finish()], [], tmp_path)

    assert [m["id"] for m in held] == ["m2", "k1-result", "g1"]


def test_a_call_drawn_over_under_its_own_id_replays_from_every_seq(tmp_path: Path) -> None:
    drawn = [*_asked("k1"), _chart("k1", [1]), *_called("k3", ["{}"])]
    run = [*_begin(), *drawn, *_reasoning("g4", "hm"), _answered("k1"), *_finish()]

    held = _every_cut(run, [], tmp_path)

    assert [m["id"] for m in held] == ["k1", "k3", "k3-result", "g4", "k1-result"]


def test_a_call_drawn_over_while_open_under_its_own_id_replays_from_every_seq(
    tmp_path: Path,
) -> None:
    start, *rest = _asked("k1")
    run = [*_begin(), start, _chart("k1", [1]), *rest, _answered("k1"), *_finish()]

    assert [m["id"] for m in _every_cut(run, [], tmp_path)] == ["k1", "k1-result"]


def test_an_open_call_whose_message_a_drawing_erases_keeps_its_result_before_a_later_one(
    tmp_path: Path,
) -> None:
    earlier = {"id": "c0", "role": "activity", "activityType": "chart", "content": {"p": []}}
    start, *rest = _asked("k1", parentMessageId="m2")
    drawn = [*_text("m2", "Plotting"), start, _chart("m2", [1]), _chart("c3", [3]), *rest]
    run = [*_begin(), *drawn, _answered("k1"), *_reasoning("g1", "hm"), *_finish()]

    held = _every_cut(run, [*_THREAD, earlier], tmp_path)

    assert [m["id"] for m in held][-4:] == ["m2", "c3", "k1-result", "g1"]


_EARLIER = [
    {"id": "u0", "role": "user", "content": "first"},
    {"id": "a0", "role": "assistant", "content": "earlier"},
    _USER,
]


@pytest.mark.parametrize(
    ("run", "ids"),
    [
        (_called("k1", ["{}"], parentMessageId="a0"), ["k1", "k1-result"]),
        (
            [*_called("k1", ["{}"], parentMessageId="a0"), *_reasoning("g1", "hm")],
            ["k1", "k1-result", "g1"],
        ),
        (
            [*_text("m1", "so"), *_called("k1", ["{}"], parentMessageId="a0"), _chart("c1", [2])],
            ["m1", "k1", "k1-result", "c1"],
        ),
        (
            [e for k in ("k1", "k2") for e in _called(k, ["{}"], parentMessageId="a0")],
            ["k1", "k1-result", "k2", "k2-result"],
        ),
    ],
    ids=["alone", "then a thought", "after text", "twice"],
)
def test_a_call_whose_earlier_parent_a_drawing_erased_replays_from_every_seq(
    tmp_path: Path, run: list[dict[str, Any]], ids: list[str]
) -> None:
    held = _every_cut([*_begin(), _chart("a0", [1]), *run, *_finish()], _EARLIER, tmp_path)

    assert [m["id"] for m in held] == ["u0", "a0", "u-r1", *ids]
    assert held[1]["role"] == "activity"


def test_a_call_whose_parent_is_an_earlier_message_replays_in_it_from_every_seq(
    tmp_path: Path,
) -> None:
    run = [*_begin(), *_called("k1", ["{", "}"], parentMessageId="a0"), *_text("m1", "ok")]

    held = _every_cut([*run, *_finish()], _EARLIER, tmp_path)

    assert [m["id"] for m in held] == ["u0", "a0", "k1-result", "u-r1", "m1"]
    assert held[1]["toolCalls"][0]["function"]["arguments"] == "{}"


def test_an_open_call_in_an_earlier_message_a_drawing_erases_replays_from_every_seq(
    tmp_path: Path,
) -> None:
    start, *rest = _called("k1", ["{}"], parentMessageId="a0")
    run = [*_begin(), start, _chart("a0", [1]), *rest]
    again = _called("k2", ["{}"], parentMessageId="a0")

    held = _every_cut([*run, *again, *_finish()], _EARLIER, tmp_path)

    assert [m["id"] for m in held] == ["u0", "a0", "u-r1", "k1-result", "k2", "k2-result"]


@pytest.mark.parametrize("parent", [{"parentMessageId": "a0"}, {}], ids=["its own", "none"])
def test_a_resumed_call_started_again_replays_in_its_message_from_every_seq(
    tmp_path: Path, parent: dict[str, Any]
) -> None:
    again = _called("k0", ["{", "}"], **parent)
    run = [*_begin(), *again, *_text("m1", "ok"), *_finish()]

    held = _every_cut(run, [_THREAD[0], _ASKED_BEFORE], tmp_path)

    assert [m["id"] for m in held] == ["u0", "a0", "k0-result", "m1"]
    assert held[1]["toolCalls"][0]["function"]["arguments"] == "{}"


def test_values_a_run_puts_on_an_earlier_message_and_call_replay_from_every_seq(
    tmp_path: Path,
) -> None:
    value = {"type": "REASONING_ENCRYPTED_VALUE", "encryptedValue": "sig"}
    on_call = value | {"subtype": "tool-call", "entityId": "k0"}
    on_message = value | {"subtype": "message", "entityId": "a0"}
    run = [*_begin(), _answered("k0"), on_call, on_message, *_text("m1", "ok"), *_finish()]

    held = _every_cut(run, [_THREAD[0], _ASKED_BEFORE], tmp_path)

    assert (held[1]["encryptedValue"], held[1]["toolCalls"][0]["encryptedValue"]) == ("sig", "sig")


def test_an_earlier_calls_answer_between_two_drawings_stays_there_from_every_seq(
    tmp_path: Path,
) -> None:
    calls = [*_ASKED_BEFORE["toolCalls"], {**_ASKED_BEFORE["toolCalls"][0], "id": "k00"}]
    other = {"id": "k00-result", "role": "tool", "toolCallId": "k00", "content": "ok"}
    stored = [_THREAD[0], {**_ASKED_BEFORE, "toolCalls": calls}, other]
    drawn = [_chart("c1", [1]), _answered("k0"), _chart("c2", [2]), _chart("c3", [3])]

    held = _every_cut([*_begin(), *drawn, *_reasoning("g1", "hm"), *_finish()], stored, tmp_path)

    assert [m["id"] for m in held][2:] == ["k00-result", "c1", "k0-result", "c2", "c3", "g1"]


@pytest.mark.parametrize("drawn_first", [False, True], ids=["called then drawn", "drawn first"])
def test_a_saved_run_that_drew_over_the_earlier_parent_of_its_call_replays_from_every_seq(
    tmp_path: Path, drawn_first: bool
) -> None:
    drawn = [_chart("a0", [1])]
    asked = _called("k1", ["{}"], parentMessageId="a0")
    run = [*_begin(), *(drawn if drawn_first else []), *asked, *drawn, *_finish()]
    before = _EARLIER if drawn_first else _EARLIER[:2]

    held = _after_the_run(run, before, before, tmp_path)

    own = ["u-r1", "k1", "k1-result"] if drawn_first else ["k1-result"]
    assert [m["id"] for m in held] == ["u0", "a0", *own]


def test_a_drawing_over_a_run_message_leaves_an_earlier_answer_before_a_merged_drawing(
    tmp_path: Path,
) -> None:
    earlier = {**_THREAD[1], "id": "c0"}
    drawn = [_answered("k0"), _chart("c1", [1], replace=False), *_reasoning("g1", "hm")]
    run = [*_begin(), *drawn, *_text("m1", "ok"), _chart("m1", [2]), *_finish()]

    held = _every_cut(run, [_THREAD[0], _ASKED_BEFORE, earlier], tmp_path)

    assert [m["id"] for m in held] == ["u0", "a0", "c0", "k0-result", "c1", "g1", "m1"]


@pytest.mark.parametrize("echoed", [[], _THREAD], ids=["alone", "echoed"])
def test_a_call_naming_an_earlier_drawing_the_run_then_redraws_replays_from_every_seq(
    echoed: list[dict[str, Any]], tmp_path: Path
) -> None:
    asked = _called("k1", ["{}"], parentMessageId="e1")
    messages = [*echoed, _USER]
    sent = {"threadId": "t1", "runId": "r1", "messages": messages, "tools": [], "context": []}
    begun = {**_begin()[0], "input": sent}
    run = [begun, *asked, _chart("e1", [1]), *_text("m1", "ok"), *_finish()]

    held = _every_cut(run, [*_THREAD, _USER], tmp_path)

    assert [m["id"] for m in held] == ["u0", "e1", "u-r1", "k1", "k1-result", "m1"]


def test_a_saved_run_that_asked_again_after_drawing_over_the_call_replays_from_the_start(
    tmp_path: Path,
) -> None:
    again = _called("k0", ["{}"], parentMessageId="a0")
    again[-1] = again[-1] | {"messageId": "k0-again"}
    run = [*_begin(), _answered("k0"), _chart("a0", [1]), *again, _chart("a0", [2]), *_finish()]
    before = [_THREAD[0], _ASKED_BEFORE]
    live = _verify({"live": {"streams": [_sse(run)], "messages": before}}, tmp_path)
    stored = live["results"]["live"]["messages"]
    head, cut = replay_head(log_of(run), stored, after=0)
    replay = {"streams": [_sse([*head, *run[cut:]])], "messages": before}

    held = _verify({"fresh": replay}, tmp_path)["results"]["fresh"]["messages"]

    assert held == stored
    assert [m["id"] for m in held] == ["u0", "a0", "k0-result", "k0", "k0-again"]


def test_a_saved_run_that_merged_into_the_earlier_drawing_its_call_named_replays_from_every_seq(
    tmp_path: Path,
) -> None:
    asked = _called("k1", ["{}"], parentMessageId="e1")
    merged = _chart("e1", [1], replace=False, metadata={"k": 1})
    before = [*_THREAD, _USER]

    held = _after_the_run([*_begin(), *asked, merged, *_finish()], before, before, tmp_path)

    assert (held[1]["content"], held[1]["metadata"]) == ({"series": []}, {"k": 1})


def test_a_resumed_call_drawn_over_while_open_again_replays_from_every_seq(tmp_path: Path) -> None:
    start, *rest = _called("k0", ["{}"], parentMessageId="a0")
    run = [*_begin(), start, _chart("a0", [1]), *rest, *_text("m1", "ok"), *_finish()]

    held = _every_cut(run, [_THREAD[0], _ASKED_BEFORE], tmp_path)

    assert [(m["id"], m["role"]) for m in held][:2] == [("u0", "user"), ("a0", "activity")]


def test_a_resumed_call_started_again_with_metadata_replays_it_from_every_seq(
    tmp_path: Path,
) -> None:
    again = _called("k0", ["{}"], parentMessageId="a0", **_STAMP)

    held = _every_cut([*_begin(), *again, *_finish()], [_THREAD[0], _ASKED_BEFORE], tmp_path)

    assert held[1]["toolCalls"][0]["metadata"] == _STAMP["metadata"]


def test_a_call_on_an_earlier_message_the_run_echoed_too_replays_from_every_seq(
    tmp_path: Path,
) -> None:
    sent = {"threadId": "t1", "runId": "r1", "messages": _EARLIER, "tools": [], "context": []}
    asked = _called("k1", ["{}"], parentMessageId="a0")
    run = [{**_begin()[0], "input": sent}, *asked, *_text("m1", "ok"), *_finish()]

    held = _every_cut(run, _EARLIER, tmp_path)

    assert [m["id"] for m in held] == ["u0", "a0", "k1-result", "u-r1", "m1"]


def test_a_saved_run_that_echoed_the_parent_it_drew_over_replays_from_every_seq(
    tmp_path: Path,
) -> None:
    before = [*_THREAD, _USER, {"id": "a9", "role": "assistant", "content": "hi"}]
    sent = {"threadId": "t1", "runId": "r1", "messages": before, "tools": [], "context": []}
    asked = _called("k1", ["{}"], parentMessageId="a9")[:-1]
    run = [{**_begin()[0], "input": sent}, *asked, _chart("a9", [1]), *_finish()]

    held = _after_the_run(run, before, before, tmp_path)

    assert [(m["id"], m["role"]) for m in held][-1] == ("a9", "activity")


def test_an_echoed_call_answered_then_started_again_replays_from_every_seq(tmp_path: Path) -> None:
    before = [_THREAD[0], _ASKED_BEFORE]
    sent = {"threadId": "t1", "runId": "r1", "messages": before, "tools": [], "context": []}
    again = _called("k0", ["{}"])
    again[-1] = again[-1] | {"messageId": "k0-again"}

    run = [{**_begin()[0], "input": sent}, _answered("k0"), *again, *_finish()]
    held = _every_cut(run, before, tmp_path)

    assert [m["id"] for m in held][:2] == ["u0", "a0"]


def _owned(events: list[dict[str, Any]], run_id: str = "s1") -> list[dict[str, Any]]:
    return [event | {"subagentRunId": run_id} for event in events]


def _delegated(*events: dict[str, Any]) -> list[dict[str, Any]]:
    helpers = ("s1", "s2")
    started = [{"type": "SUBAGENT_STARTED", "subagentRunId": s, "name": "helper"} for s in helpers]
    finished = [{"type": "SUBAGENT_FINISHED", "subagentRunId": s} for s in helpers]
    return [*_begin(), *started, *events, *finished, *_finish()]


def _redrawn_while_open(shape: str) -> list[dict[str, Any]]:
    parent = {} if shape == "own id" else {"parentMessageId": "m1"}
    start, args, end = _owned(_asked("k1", **parent))
    drawn = _owned([_chart("k1" if shape == "own id" else "m1", [1])])
    if shape == "replaced":
        made = _owned(_text("m1", "Plotting"))
        return [*made, start, args, *drawn, *_owned([_chart("m1", [2])], "s2"), end]
    if shape == "patched":
        points = _op("replace", "/series/0/points", value=[2])
        later = _owned([*_reasoning("g1", "hm"), _patch("m1", points)])
        return [start, args, *drawn, _patch("m1", points, subagentRunId="s1"), *later, end]
    return [start, *drawn, args, end]


@pytest.mark.parametrize("shape", ["replaced", "patched", "own id"])
def test_a_subagents_open_call_in_a_message_drawn_over_replays_from_every_seq(
    tmp_path: Path, shape: str
) -> None:
    held = _every_cut(_delegated(*_redrawn_while_open(shape)), [], tmp_path)

    assert held[0]["role"] == "activity"


_DELEGATED_EARLIER = [_EARLIER[0], *_owned([_EARLIER[1]]), _USER]


def test_a_subagents_open_call_in_an_earlier_message_drawn_over_replays_from_every_seq(
    tmp_path: Path,
) -> None:
    start, args, end, result = _owned(_called("k1", ["{}"], parentMessageId="a0"))
    run = _delegated(start, *_owned([_chart("a0", [1])]), args, end, result)

    held = _every_cut(run, _DELEGATED_EARLIER, tmp_path)

    assert [m["id"] for m in held] == ["u0", "a0", "u-r1", "k1-result"]


def test_a_subagents_message_drawn_over_and_not_yet_replayed_keeps_its_owner_from_every_seq(
    tmp_path: Path,
) -> None:
    events = [*_text("m1", "Plotting"), _chart("m1", [1]), *_reasoning("g1", "hm")]

    held = _every_cut(_delegated(*_owned(events)), [], tmp_path)

    assert [m["id"] for m in held] == ["m1", "g1"]


def test_a_saved_run_that_drew_over_a_subagents_earlier_parent_replays_from_every_seq(
    tmp_path: Path,
) -> None:
    asked = _owned(_called("k1", ["{}"], parentMessageId="a0"))
    run = _delegated(*asked, *_owned([_chart("a0", [1])]))
    before = _DELEGATED_EARLIER[:2]

    held = _after_the_run(run, before, before, tmp_path)

    assert [m["id"] for m in held] == ["u0", "a0", "k1-result"]


def _from_everywhere(
    run: list[dict[str, Any]],
    before: list[dict[str, Any]],
    tmp_path: Path,
    stored: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """``run`` replayed from every seq to each client, over ``stored`` or the row saved or not."""
    live = _verify({"live": {"streams": [_sse(run)], "messages": before}}, tmp_path)
    held, log, cases = live["results"]["live"]["messages"], log_of(run), {}
    rows = [("unsaved", before), ("saved", held)] if stored is None else [("altered", stored)]
    for name, row in rows:
        replays = []
        for after in range(len(log) + 1):
            head, cut = replay_head(log, row, after=after)
            replays.append(_sse([*head, *(e.event for e in log[cut:])]))
        for client, holds in (("fresh", before), ("empty", []), ("row", row)):
            if name != "unsaved" or client != "row":
                found = {f"{client}-{i}": [r] for i, r in enumerate(replays)}
                cases |= {
                    f"{name}-{k}": {"streams": s, "messages": holds} for k, s in found.items()
                }
        cases |= {f"{name}-{k}": c for k, c in _rewound(run, replays, before).items()}
    results = _verify(cases, tmp_path)["results"]
    refused = {name: r["error"] for name, r in results.items() if not r["ok"]}
    return {
        "live": held,
        "refused": refused,
        "wrong": [name for name, r in results.items() if r.get("messages", held) != held],
    }


_HELD_CALL = {**_ASKED_BEFORE, "id": "a1"}
_HELD_TEXT = {"id": "a1", "role": "assistant", "content": "earlier"}


@pytest.mark.parametrize(
    ("run", "before", "ids", "cuts"),
    [
        ([_answered("k0"), *_asked("k0")], [], ["k0-result", "k0"], ""),
        (
            [_answered("k0"), _chart("a1", [1]), *_asked("k0", parentMessageId="a1")],
            [_HELD_CALL],
            ["a1", "k0-result", "k0"],
            "",
        ),
        ([*_asked("k0"), _chart("a1", [1])], [_HELD_CALL], ["a1"], "unsaved"),
        (
            [*_asked("k1", parentMessageId="u-r1"), *_called("k3", ["{}"], parentMessageId="a1")],
            [_HELD_TEXT, _USER],
            ["a1", "k3-result", "u-r1", "k1"],
            "",
        ),
        ([_asked("k3")[0], _chart("k3", [1]), *_asked("k3")[1:]], [], ["k3"], ""),
        (
            [
                *[_chart("a1", [1]), _asked("k0")[0], _chart("k0", [2]), *_asked("k0")[1:]],
                *[_chart("c2", [3]), *_asked("k0", parentMessageId="a1")],
            ],
            [],
            ["a1", "k0", "c2", "k0"],
            "unsaved-saw-.*-after-3$",
        ),
        (
            [
                *[_answered("k0"), {**_answered("k0"), "messageId": "k0-again"}, _chart("a1", [1])],
                *[_asked("k0")[0], _chart("k0", [2]), *_asked("k0")[1:]],
            ],
            [_HELD_CALL],
            ["a1", "k0-result", "k0-again", "k0"],
            "",
        ),
        (
            [
                *[*_called("k2", ["{}"], parentMessageId="a1"), _chart("a1", [1])],
                *[_asked("k5", parentMessageId="u-r1")[0], _chart("u-r1", [2]), *_asked("k5")[1:]],
            ],
            [_HELD_TEXT, _USER],
            ["a1", "k2-result", "u-r1", "k5"],
            "saved-(saw|row|empty)",
        ),
        (
            [
                *[_answered("k0"), _asked("k0", parentMessageId="a1")[0], _chart("a1", [1])],
                *[*_asked("k0")[1:], _asked("k3", parentMessageId="u-r1")[0], _chart("u-r1", [2])],
                *[*_asked("k3")[1:], *_asked("k0")],
            ],
            [_USER, _HELD_CALL],
            ["u-r1", "a1", "k0-result", "k3", "k0"],
            "",
        ),
        (
            [
                *[_answered("k0"), _chart("a1", [1]), *_asked("k0", parentMessageId="a1")],
                *[_chart("c2", [1]), _asked("k3", parentMessageId="c2")[0], _chart("c2", [2])],
                *[_asked("k0")[0], _chart("k0", [1]), *_asked("k0")[1:]],
                *[{**_answered("k0"), "messageId": "k0-again"}, _chart("a1", [2])],
                *[*_asked("k3")[1:], _answered("k3")],
            ],
            [_HELD_CALL],
            ["a1", "k0-result", "k0", "c2", "k3", "k0-again", "k3-result"],
            "",
        ),
        (
            [
                *[*_reasoning("g1", "hm"), *_called("k2", ["{}"], parentMessageId="a1")],
                *[_chart("a1", [1]), _asked("k5", parentMessageId="u-r1")[0]],
                *[_chart("u-r1", [2]), *_asked("k5")[1:], _answered("k5")],
            ],
            [_HELD_TEXT, _USER],
            ["a1", "k2-result", "u-r1", "g1", "k5", "k5-result"],
            "(?!.*fresh-1[1-7]$)",
        ),
        (
            [
                *[_answered("k0"), *_asked("k0")],
                {
                    **{"type": "REASONING_ENCRYPTED_VALUE", "subtype": "tool-call"},
                    **{"entityId": "k0", "encryptedValue": "sealed"},
                },
            ],
            [],
            ["k0-result", "k0"],
            "",
        ),
        (
            [
                *[_chart("a1", [1]), *_asked("k0", parentMessageId="a1")],
                *[*_asked("k3", parentMessageId="a1"), _asked("k0")[0], _chart("k0", [2])],
                *[*_asked("k0")[1:], _answered("k0"), *_reasoning("g5", "hm")],
            ],
            [_HELD_CALL],
            ["a1", "k0", "k3", "k0-result", "g5"],
            "",
        ),
    ],
    ids=[
        "answered before it is asked",
        "asked again once its message is drawn over",
        "asked again and its message drawn over",
        "a call falls back beside one that does not",
        "an only call drawn over while open",
        "an id given twice",
        "answered twice then asked again and drawn over",
        "a prompt drawn over once a call falls back from it",
        "a call started twice beside one that falls back",
        "answered again with its call held twice",
        "a prompt drawn over after a thought",
        "answered before it is asked and sealed",
        "asked again under its own id once its message is drawn over",
    ],
)
def test_a_reused_or_redrawn_call_replays_to_every_client_from_every_seq(
    tmp_path: Path,
    run: list[dict[str, Any]],
    before: list[dict[str, Any]],
    ids: list[str],
    cuts: str,
) -> None:
    seen = _from_everywhere([*_begin(), *run, *_finish()], before, tmp_path)

    assert [name for name in [*seen["refused"], *seen["wrong"]] if re.match(cuts, name)] == []
    assert [m["id"] for m in seen["live"]] == ids


@pytest.mark.parametrize(
    ("run", "before", "ids", "cuts"),
    [
        (
            [_chart("a1", [1]), *_asked("k4", parentMessageId="a1"), _chart("a1", [2])],
            [_HELD_TEXT],
            ["a1", "k4"],
            "",
        ),
        (
            [
                *[_chart("c2", [1]), *_owned(_reasoning("g4", "hm"), "s2")],
                *_owned(_asked("k5", parentMessageId="c2"), "s2"),
            ],
            [],
            ["c2", "g4", "k5"],
            "",
        ),
        (
            [
                *[_answered("k0"), _chart("a1", [1])],
                *[*_asked("k4", parentMessageId="a1"), _chart("a1", [2])],
            ],
            [_HELD_CALL],
            ["a1", "k0-result", "k4"],
            "",
        ),
        (
            [
                *[*_owned(_asked("k0", parentMessageId="a1"))[:1], _chart("a1", [1])],
                *[
                    *_asked("k4", parentMessageId="a1"),
                    _chart("a1", [2]),
                    *_owned(_asked("k0"))[1:],
                ],
            ],
            [_HELD_TEXT],
            ["a1", "k4"],
            ".*-([0-5]|[89]|1.)$",
        ),
        (
            [
                *[_chart("a1", [1]), *_owned(_called("k1", ["{}"], parentMessageId="a1"))],
                *[_chart("c2", [1]), *_owned(_reasoning("g4", "hm"), "s2")],
                *_owned(_asked("k5", parentMessageId="c2"), "s2")[:1],
                *_owned([_chart("c2", [3])]),
                *_owned(_asked("k5"), "s2")[1:],
            ],
            [_HELD_TEXT],
            ["a1", "k1", "k1-result", "c2", "g4", "k5"],
            "",
        ),
        (
            [
                *[*_asked("k4", parentMessageId="a1"), _chart("a1", [1])],
                *_owned(_asked("k7", parentMessageId="a1")),
            ],
            [_HELD_TEXT],
            ["a1", "k7"],
            "",
        ),
    ],
    ids=[
        "an earlier message",
        "the run's own drawing",
        "an earlier message already answered",
        "an earlier message whose call is open",
        "the run's own drawing after an answer",
        "an earlier message another call named first",
    ],
)
def test_a_call_naming_a_message_of_another_owner_once_drawn_over_is_not_refused(
    tmp_path: Path,
    run: list[dict[str, Any]],
    before: list[dict[str, Any]],
    ids: list[str],
    cuts: str,
) -> None:
    seen = _from_everywhere(_delegated(*run), _owned(before), tmp_path)

    assert [name for name in [*seen["refused"], *seen["wrong"]] if re.match(cuts, name)] == []
    assert [m["id"] for m in seen["live"]] == ids


def test_a_saved_run_that_asked_an_echoed_call_again_and_drew_over_it_replays_from_every_seq(
    tmp_path: Path,
) -> None:
    sent = {"threadId": "t1", "runId": "r1", "messages": [_HELD_CALL], "tools": [], "context": []}
    run = [{**_begin()[0], "input": sent}, *_asked("k0"), _chart("a1", [1]), *_finish()]

    seen = _from_everywhere(run, [_HELD_CALL], tmp_path)

    assert (seen["refused"], seen["wrong"]) == ({}, [])
    assert [m["id"] for m in seen["live"]] == ["a1"]


def _echoing(run: list[dict[str, Any]], messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sent = {"threadId": "t1", "runId": "r1", "messages": messages, "tools": [], "context": []}
    return [{**run[0], "input": sent}, *run[1:]]


def _plain(*events: dict[str, Any]) -> list[dict[str, Any]]:
    return [*_begin(), *events, *_finish()]


def _asking(message_id: str, *call_ids: str, **more: Any) -> dict[str, Any]:
    calls = [{**_CALL["toolCalls"][0], "id": call_id} for call_id in call_ids]
    return {"id": message_id, "role": "assistant", "toolCalls": calls} | more


def _result_row(message_id: str, call_id: str, **more: Any) -> dict[str, Any]:
    row = {"id": message_id, "role": "tool", "toolCallId": call_id, "content": "ok"}
    return row | more


def _chart_row(message_id: str, points: int = 0, **more: Any) -> dict[str, Any]:
    content = {"p": [points]}
    row = {"id": message_id, "role": "activity", "activityType": "chart", "content": content}
    return row | more


def _opened(call_id: str, **start: Any) -> dict[str, Any]:
    return _asked(call_id, **start)[0]


def _closed(call_id: str, **more: Any) -> dict[str, Any]:
    return _asked(call_id)[-1] | more


def _reply(message_id: str, call_id: str, **more: Any) -> dict[str, Any]:
    return _answered(call_id) | {"messageId": message_id} | more


def _draw(message_id: str, points: int, **more: Any) -> dict[str, Any]:
    return _chart(message_id, [points]) | {"content": {"p": [points]}} | more


def _event(kind: str, message_id: str, **more: Any) -> dict[str, Any]:
    return {"type": kind, "messageId": message_id} | more


_THOUGHT_ROW = {"id": "g1", "role": "reasoning", "content": "hm"}
_HELD_TWICE = [
    _asking("a1", "k0"),
    _asking("a2", "k0"),
    _THREAD[0],
    _result_row("k0-r", "k0"),
]
_OWNED_CHART_ROW = _chart_row("c0", subagentRunId="s1")


@pytest.mark.parametrize(
    ("run", "before"),
    [
        (
            _echoing(_plain(*_asked("c0", parentMessageId="a1"), _chart("a1", [1])), [_NEW]),
            [_HELD_TEXT, _chart_row("c0")],
        ),
        (
            _echoing(
                _delegated(
                    *_called("k4", ["{}"], parentMessageId="a1"),
                    _asked("k6", parentMessageId="c0")[0],
                    _chart("c0", [1]),
                    _asked("k6")[-1],
                ),
                [_THREAD[0], _HELD_TEXT, _OWNED_CHART_ROW, _NEW],
            ),
            [_HELD_TEXT, _OWNED_CHART_ROW],
        ),
        (_plain(*_asked("k1", parentMessageId="a1"), _chart("a1", [1])), []),
        (
            _echoing(
                _plain(
                    *_asked("k1", parentMessageId="c0"),
                    _chart("c0", [1]),
                    _answered("k1"),
                    *_asked("k1"),
                ),
                [_chart_row("c0"), _NEW],
            ),
            [_chart_row("c0")],
        ),
        (_echoing(_plain(), [{**_HELD_TEXT, "content": "as sent"}, _NEW]), [_HELD_TEXT]),
        (_plain(_answered("k1"), *_asked("k1", metadata={"y": 1})), []),
        (
            _echoing(
                _plain(
                    _chart("u0", [1]),
                    *(event | {"metadata": {"x": 2}} for event in _text("u0", "d")),
                ),
                [],
            ),
            [],
        ),
        (
            _plain(
                *_asked("k1", parentMessageId="m1"),
                _text("m1", "d")[0] | {"metadata": {"x": 1}},
                _text("m1", "d")[-1],
            ),
            [],
        ),
        (_plain(*_asked("k1", parentMessageId="m1"), *_text("m1", "d")), []),
        (_plain(_answered("k1") | {"metadata": {"y": 1}}, _answered("k1")), []),
        (_delegated(*_owned([_answered("k1")]), _answered("k1")), []),
        (
            _delegated(
                *_owned([_chart("a1", [1])]),
                _asked("k1", parentMessageId="a1")[0],
                *_reasoning("g1", "hm"),
                _asked("k1")[-1],
            ),
            [],
        ),
        (
            _delegated(
                *_owned(_text("m1", "d")),
                *_reasoning("g1", "hm"),
                *_owned(_asked("k1", parentMessageId="m1")),
            ),
            [],
        ),
        (
            _plain(
                *_called("k1", ["{}"], parentMessageId="a1"),
                _chart("u1", [1], replace=False),
            ),
            [_HELD_TEXT, _NEW],
        ),
        (
            _echoing(
                _plain(
                    _asked("k1")[0],
                    _chart("k1", [1]),
                    _asked("k1")[-1],
                    _answered("k1"),
                    *_reasoning("g1", "hm"),
                ),
                [_NEW],
            ),
            [],
        ),
        (
            _echoing(_plain(_answered("k0") | {"messageId": "k0-late"}), [_NEW]),
            [_asking("a0", "k0"), _chart_row("c0"), _NEW],
        ),
        (
            _plain(
                _answered("k1") | {"messageId": "first"},
                *_asked("k1"),
                _answered("k1") | {"messageId": "second"},
            ),
            [],
        ),
        (
            _plain(
                *_asked("k2"),
                _chart("k2", [1]),
                _answered("k0") | {"messageId": "k0-late"},
                _chart("c9", [2]),
            ),
            [_asking("a0", "k0", "k00", subagentRunId="s1")],
        ),
        (
            _echoing(
                _plain(
                    *_asked("k1", parentMessageId="a1"),
                    _chart("a1", [1]),
                    *_asked("k1")[::2],
                ),
                [],
            ),
            [],
        ),
        (
            _plain(),
            [
                _asking("a1", "k1"),
                _THOUGHT_ROW,
                _result_row("k1-r", "k1"),
                _asking("a2", "k1"),
            ],
        ),
        (
            _echoing(
                _plain(
                    *_asked("k2", parentMessageId="k1-r"),
                    _chart("k1-r", [1]),
                    *_text("k2", "d"),
                ),
                [_asking("a2", "k0"), _asking("a3", "a3", "k1")],
            ),
            [_result_row("k1-r", "k1")],
        ),
        (_plain(*_asked("k1", parentMessageId="a2"), _chart("a2", [1])), _HELD_TWICE),
    ],
    ids=[
        "a call under an earlier chart's id, in a message then drawn over",
        "a call drawn over while open, in a subagent's earlier chart",
        "a run's own message drawn over",
        "a call asked again, first in an echoed chart",
        "an earlier message echoed reworded",
        "answered before it starts with metadata",
        "a text with metadata under a drawing's id",
        "metadata on a message a call opened, with no text",
        "a text under the id of a message a call opened",
        "answered twice, the first time with metadata",
        "a subagent's answer, then the run's to the same call",
        "a call naming a subagent's drawing",
        "a subagent's call in its own text, past a thought",
        "a drawing added onto a user message",
        "drawn over while open, then answered before a thought",
        "a late answer to an earlier call before a chart and a prompt",
        "answered before it is asked and again after",
        "a late answer, between drawings, to a subagent's earlier call",
        "started again once its message is drawn over",
        "an earlier call held twice around a thought",
        "echoed messages ahead of an earlier answer",
        "drawn over, a second message holding an earlier call",
    ],
)
def test_a_replay_from_every_seq_ends_as_the_stream_did(
    tmp_path: Path, run: list[dict[str, Any]], before: list[dict[str, Any]]
) -> None:
    seen = _from_everywhere(run, before, tmp_path)

    assert (seen["refused"], seen["wrong"]) == ({}, [])


_CALL_THEN_THOUGHT = [_asking("a9", "k10"), {"id": "g11", "role": "reasoning", "content": "hm"}]
_MORE_THOUGHTS = [
    {"id": "g12", "role": "reasoning", "content": "so"},
    {"id": "g13", "role": "reasoning", "content": "ah"},
]


@pytest.mark.parametrize(
    ("run", "before", "ids"),
    [
        (
            _plain(_opened("k13", parentMessageId="p14"), _reply("x", "k10"), _closed("k13")),
            _CALL_THEN_THOUGHT,
            ["a9", "x", "g11", "p14"],
        ),
        (
            _plain(*_text("p14", "d"), _reply("x", "k10")),
            [*_CALL_THEN_THOUGHT, *_MORE_THOUGHTS],
            ["a9", "x", "g11", "g12", "g13", "p14"],
        ),
        (
            _plain(_reply("x", "k10"), *_text("p14", "d")),
            _CALL_THEN_THOUGHT,
            ["a9", "x", "g11", "p14"],
        ),
        (
            _plain(
                *_text("p14", "d"),
                _reply("x", "k10", metadata={"m": 1}),
                {
                    "type": "REASONING_ENCRYPTED_VALUE",
                    "subtype": "message",
                    "entityId": "x",
                    "encryptedValue": "sealed",
                },
                _reply("y", "k10"),
            ),
            _CALL_THEN_THOUGHT,
            ["a9", "x", "y", "g11", "p14"],
        ),
        (
            _delegated(
                _opened("k13", parentMessageId="p14", subagentRunId="s1"),
                _reply("x", "k10", subagentRunId="s1"),
                _closed("k13", subagentRunId="s1"),
            ),
            [_asking("a9", "k10", subagentRunId="s1"), _CALL_THEN_THOUGHT[1]],
            ["a9", "x", "g11", "p14"],
        ),
        (
            _plain(_reply("x", "k10"), *_text("p14", "d")),
            [_result_row("h", "k10"), _CALL_THEN_THOUGHT[0], _USER],
            ["h", "a9", "x", "u-r1", "p14"],
        ),
        (
            _plain(_reply("x", "k10"), *_text("p14", "d")),
            [_asking("a9", "k11", "k10"), _USER, _result_row("h", "k11"), _CALL_THEN_THOUGHT[1]],
            ["a9", "x", "u-r1", "h", "g11", "p14"],
        ),
        (
            _plain(_reply("x", "k10"), *_text("p14", "d")),
            [
                *[_CALL_THEN_THOUGHT[0], _result_row("h1", "k10"), _CALL_THEN_THOUGHT[1]],
                *[_result_row("h2", "k10"), _MORE_THOUGHTS[0]],
            ],
            ["a9", "h1", "x", "g11", "h2", "g12", "p14"],
        ),
        (
            _plain(_reply("x", "k10"), _reply("y", "k10"), *_text("p14", "d")),
            [_CALL_THEN_THOUGHT[0], _asking("a12", "k10"), _USER],
            ["a9", "y", "a12", "x", "u-r1", "p14"],
        ),
    ],
    ids=[
        "after a call opens",
        "after a text, past several thoughts",
        "before a text",
        "twice, the first sealed",
        "a subagent's, after its next call opens",
        "with an answer ahead of the call",
        "beside a call answered past a prompt",
        "between answers held already",
        "twice, to a call two messages hold",
    ],
)
def test_a_late_answer_to_an_earlier_turns_call_replays_next_to_it_for_every_client(
    tmp_path: Path, run: list[dict[str, Any]], before: list[dict[str, Any]], ids: list[str]
) -> None:
    seen = _from_everywhere(run, before, tmp_path)

    assert (seen["refused"], seen["wrong"]) == ({}, [])
    assert [m["id"] for m in seen["live"]] == ids


@pytest.mark.parametrize("echoed", [None, []], ids=["no input", "nothing echoed"])
def test_a_row_holding_a_drawing_where_the_run_put_its_call_replays_from_every_seq(
    tmp_path: Path, echoed: list[dict[str, Any]] | None
) -> None:
    run = _plain(*_called("k1", ["{}"], parentMessageId="a1"), _chart("a1", [1]))
    run = run if echoed is None else _echoing(run, echoed)
    row = [_chart_row("a1"), _result_row("k1-result", "k1")]

    seen = _from_everywhere(run, [], tmp_path, stored=row)

    assert (seen["refused"], seen["wrong"]) == ({}, [])


@pytest.mark.parametrize(
    ("run", "before", "stored", "agreed"),
    [
        pytest.param(
            _plain(
                _opened("k0", parentMessageId="a1"),
                _reply("a1", "a1"),
                _closed("k0"),
                _draw("u0", 2),
            ),
            [_THREAD[0]],
            [],
            "(altered-fresh-2|altered-saw-5-after-0)$",
            id="a result under the id an open call names as its parent",
        ),
        pytest.param(
            _plain(
                _reply("m1", "k0"),
                _reply("k0-r", "k0"),
                _reply("m1", "k2"),
                _draw("m1", 3, replace=False),
            ),
            [_asking("a3", "k0", subagentRunId="s1"), _asking("a1", "a1", subagentRunId="s2")],
            None,
            "(saved-fresh-2|saved-fresh-0)$",
            id="two results under one id, then a merge onto it",
        ),
        pytest.param(
            _plain(
                _opened("k0"),
                _draw("k0", 1),
                _opened("a1", subagentRunId="s2", parentMessageId="k0"),
                _closed("a1"),
                _closed("k0"),
            ),
            [],
            None,
            "(saved-fresh-0)$",
            id="a subagent's call onto an open call's drawn-over message",
        ),
        pytest.param(
            _plain(
                _draw("a1", 1),
                _draw("k0", 1),
                _opened("k2"),
                _closed("k2"),
                _opened("k0", parentMessageId="a1"),
                _closed("k0"),
                _draw("a1", 4, replace=False),
            ),
            [],
            None,
            "(saved-fresh-6|unsaved-fresh-0)$",
            id="a call onto a drawn message beside a drawing under a call id",
        ),
        pytest.param(
            _plain(
                _reply("c0", "k2", metadata={"x": 3}),
                _reply("c0", "c0", content="no"),
                _reply("k0-r4", "k0", content="no"),
                _draw("c0", 3, metadata={"x": 1}, activityType="table"),
                _reply("k0-r6", "k0"),
            ),
            [],
            None,
            "(saved-fresh-2)$",
            id="results under the id of the drawing over them",
        ),
        pytest.param(
            _plain(
                _draw("k2", 1),
                _reply("k0-r", "k0", content="no"),
                _reply("k2-r", "k2", metadata={"x": 3}),
            ),
            [_asking("a2", "k0"), _THOUGHT_ROW, _asking("k2", "k2"), _NEW],
            [
                _asking("a2", "k0"),
                _result_row("k0-r", "k0", content="no"),
                _THOUGHT_ROW,
                _chart_row("k2", 1),
                _NEW,
            ],
            "",
            id="answers to two earlier calls, one message drawn over",
        ),
        pytest.param(
            _echoing(
                _plain(
                    _draw("a1", 2),
                    _draw("a1-r", 1, activityType="table"),
                    _event("TEXT_MESSAGE_START", "a1", role="user"),
                    _event("TEXT_MESSAGE_END", "a1"),
                    _event("TEXT_MESSAGE_START", "a1-r", role="user"),
                    _event("TEXT_MESSAGE_END", "a1-r", metadata={"x": 3}),
                ),
                [_result_row("a1-r", "a1", content="sent"), _chart_row("c0", 0)],
            ),
            [_chart_row("c0", 0), _asking("a1", "a1")],
            [],
            "",
            id="texts under the ids of two drawings the run made",
        ),
        pytest.param(
            _delegated(
                _draw("a1", 1, replace=False, subagentRunId="s1"),
                _opened("k4", parentMessageId="a1", subagentRunId="s2"),
                _draw("a1", 1),
                _closed("k4", subagentRunId="s2"),
            ),
            [_asking("a1", "k0", content="earlier", subagentRunId="s2")],
            None,
            "",
            id="a merge ahead of a subagent's call on the same message",
        ),
        pytest.param(
            _plain(
                _reply("k2-r2", "k2"),
                _opened("k2", parentMessageId="t2"),
                _closed("k2"),
                _draw("t2", 3, metadata={"x": 2}, activityType="table"),
            ),
            [_result_row("t2", "k1")],
            [_chart_row("t2", 3, metadata={"x": 2}, activityType="table"), _asking("k2", "k2")],
            "(altered-row-0)$",
            id="a call naming a result's id the run then draws",
        ),
        pytest.param(
            _plain(
                _opened("k2", parentMessageId="a1"),
                _closed("k2"),
                _reply("k2-r", "k2"),
                _draw("a1", 1),
                _reply("k0-re5", "k0"),
                _draw("c6", 6),
            ),
            [_asking("a1", "k0", content="earlier"), _result_row("k0-r", "k0"), _NEW],
            None,
            "(unsaved-fresh-4)$",
            id="a late answer past a drawing over a called message",
        ),
        pytest.param(
            _delegated(
                _draw("m1", 1, subagentRunId="s2"),
                _draw("u0", 1, metadata={"y": 3}),
                _opened("k1", parentMessageId="u0"),
                _closed("k1"),
                _draw("u0", 2),
                _opened("k1", parentMessageId="u0"),
                _closed("k1"),
            ),
            [_THREAD[0]],
            [_chart_row("u0", 2, metadata={"y": 3}), _asking("k1", "k1")],
            "(altered-row-0)$",
            id="a call started twice on a prompt drawn over",
        ),
        pytest.param(
            _delegated(
                _reply("k1-r0", "k1", content="no", metadata={"x": 2}),
                _draw("k1", 1, replace=False),
            ),
            [
                _result_row("k1-r0", "k1", content="no", metadata={"x": 2}),
                _chart_row("k1", 1),
                _NEW,
            ],
            [
                _result_row("k1-r0", "k1", content="no", metadata={"x": 2}),
                _chart_row("k1", 1),
                _NEW,
            ],
            "(altered-fresh-0)$",
            id="a merge under the id of an answered call",
        ),
        pytest.param(
            _plain(_opened("k1", parentMessageId="a1"), _closed("k1"), _chart("a1", [1])),
            [_asking("a1", "k0"), _asking("a2", "k0"), _THREAD[0], _result_row("k0-r", "k0")],
            None,
            "(unsaved-fresh-3)$",
            id="a drawn-over call after two messages holding an earlier one",
        ),
        pytest.param(
            _plain(
                _reply("k0-re1", "k0"),
                _draw("a1", 3),
                _opened("k4", parentMessageId="a1"),
                _closed("k4"),
            ),
            [_asking("a1", "k0", content="earlier", subagentRunId="s1"), _NEW],
            None,
            "(unsaved-fresh-0)$",
            id="a subagent's earlier message drawn over, then called",
        ),
        pytest.param(
            _plain(
                _opened("k0", metadata={"x": 3}),
                _closed("k0"),
                _draw("c0", 1, replace=False),
                _opened("k1", parentMessageId="a1"),
                _reply("c0", "k1"),
                _draw("c0", 1, replace=False, activityType="table"),
                _closed("k1"),
            ),
            [{"id": "a1", "role": "assistant", "content": "e"}],
            None,
            "(unsaved-saw-4-after-2)$",
            id="results and merges sharing an id around an open call",
        ),
        pytest.param(
            _plain(_reply("x", "k10"), _draw("x", 1)),
            [_CALL_THEN_THOUGHT[0], _USER],
            None,
            "unsaved-(fresh-2|saw-[34]-after-2)$",
            id="a late answer the run then draws over",
        ),
        pytest.param(
            _plain(_reply("r", "k10"), *_text("p14", "d")),
            [*_CALL_THEN_THOUGHT, _result_row("r", "k10"), _USER],
            None,
            "(unsaved|saved)-(fresh|row)-[2-6]$",
            id="an answer the thread holds past a thought, given again",
        ),
        pytest.param(
            _plain(_reply("x", "k10"), _reply("r", "k10")),
            [_CALL_THEN_THOUGHT[0], _result_row("r", "k10"), _USER],
            None,
            "unsaved-saw-4-after-3$",
            id="a late answer, then one the thread holds given again",
        ),
        pytest.param(
            _plain(_reply("r", "k10")),
            [*_CALL_THEN_THOUGHT, _result_row("r", "k10"), _USER],
            [_CALL_THEN_THOUGHT[0], _result_row("r", "k10"), _USER],
            "altered-fresh-[23]$",
            id="an answer past a thought the row lacks, given again",
        ),
        pytest.param(
            _plain(
                _opened("g11", parentMessageId="p14"),
                _closed("g11"),
                _reply("x", "k10"),
                _draw("g11", 1),
            ),
            [*_CALL_THEN_THOUGHT, _MORE_THOUGHTS[0]],
            None,
            "unsaved-saw-(5-after-4|6-after-[45])$",
            id="a late answer before a thought the run then draws over",
        ),
        pytest.param(
            _plain(_reply("x", "k10"), *_asked("k1"), _reply("y", "k1"), _draw("y", 1)),
            _CALL_THEN_THOUGHT,
            None,
            "(unsaved|saved)-fresh",
            id="a late answer, then one the run draws over",
        ),
        pytest.param(
            _echoing(_plain(_reply("x", "k10"), _draw("c1", 1)), _CALL_THEN_THOUGHT[::-1]),
            _CALL_THEN_THOUGHT[::-1],
            [_CALL_THEN_THOUGHT[0], _result_row("x", "k10"), _chart_row("c1", 1)],
            "altered-fresh-[234]$",
            id="a late answer, the row without the thought before its call",
        ),
    ],
)
def test_the_cases_the_client_accepts_of_a_run_reusing_ids_stay_accepted(
    tmp_path: Path,
    run: list[dict[str, Any]],
    before: list[dict[str, Any]],
    stored: list[dict[str, Any]] | None,
    agreed: str,
) -> None:
    # A pattern names single cases where other replays of the same run still differ from it.
    seen = _from_everywhere(run, before, tmp_path, stored=stored)

    assert [name for name in [*seen["refused"], *seen["wrong"]] if re.match(agreed, name)] == []
