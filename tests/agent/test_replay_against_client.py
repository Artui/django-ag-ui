from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.registry.decorator import tool
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai.models.function import DeltaThinkingPart, DeltaToolCall, FunctionModel

from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.agent.replay_head import replay_head
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.agent.test_events_view import _body, _drain, _factory, _Gate, _route, _settled, _started
from tests.agent.test_reattach import _logged, _start, _Steps
from tests.agent.test_replay_head import SUBAGENT_RUN, log_of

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
    cases: dict[str, Any] = {"live": {"streams": [live], "messages": [_USER]}}
    for after in range(len(log) + 1):
        replay = await _replay(server, after)
        cases[f"fresh-{after}"] = {"streams": [replay], "messages": []}
        seen = "".join(f"data: {json.dumps(e.event)}\n\n" for e in log[:after])
        cases[f"reconnect-{after}"] = {"streams": [seen, replay], "messages": [_USER]}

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
