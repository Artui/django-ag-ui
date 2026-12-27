from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from ag_ui.core import ActivityDeltaEvent
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from pydantic_ai import RunContext
from pydantic_ai.messages import ToolReturn
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.toolsets import FunctionToolset

from django_ag_ui import DrawnSurfaces
from tests.agent.test_a_replay_shows_what_the_source_returns import (
    SECOND_TURNS,
    Drawing,
    chart,
    two_turns,
)
from tests.agent.test_a_run_logs_the_thread_it_began_on import _NEW, _posted, _replayed
from tests.agent.test_events_view import _factory, _route, _server
from tests.agent.test_replay_against_client import (
    _sse,
    _verify,
    pytestmark,  # noqa: F401 - the same need for node and `npm ci`
)


async def _judged(
    server: Any, held: list[dict[str, Any]], stream: str, replay: list[dict[str, Any]], path: Path
) -> list[dict[str, Any]]:
    """What the client that watched the run holds, and every client that rejoins does too."""
    detail = await _route(server, "thread")(_factory().get("/agent/threads/t1/"), thread_id="t1")
    reloaded = json.loads(detail.content)["messages"]
    seen = stream.split("\n\n")
    cases = {
        "watched": {"streams": [stream], "messages": held},
        "empty": {"streams": [_sse(replay)], "messages": []},
        "holds the thread": {"streams": [_sse(replay)], "messages": held},
        "reloaded": {"streams": [_sse(replay)], "messages": reloaded},
    }
    for k in range(1, len(seen)):
        part = "\n\n".join(seen[:k]) + "\n\n"
        cases[f"saw {k}"] = {"streams": [part, _sse(replay)], "messages": held}

    results = _verify(cases, path)["results"]

    assert {name: r["error"] for name, r in results.items() if not r["ok"]} == {}
    due = results["watched"]["messages"]
    assert [m["role"] for m in due].count("activity") >= 1
    assert [name for name, r in results.items() if r["messages"] != due] == []
    return due


@pytest.mark.parametrize("second", SECOND_TURNS)
@pytest.mark.django_db(transaction=True)
async def test_a_client_that_rejoins_holds_the_charts_of_both_turns(
    second: str, tmp_path: Path
) -> None:
    chat = Drawing(("plot", "c0"), SECOND_TURNS[second])
    held, stream = await two_turns(chat, chat.server)

    await _judged(chat.server, held, stream, await _replayed(chat.server), tmp_path)


@pytest.mark.django_db(transaction=True)
async def test_a_client_that_rejoins_holds_the_surfaces_of_both_turns(tmp_path: Path) -> None:
    chat = Drawing(("paint", "one"), ("paint", "two"))
    server = chat.serve(DrawnSurfaces(DefaultStepStore))
    held, stream = await two_turns(chat, server)

    await _judged(server, held, stream, await _replayed(server), tmp_path)


@pytest.mark.django_db(transaction=True)
async def test_a_client_that_rejoins_a_live_run_holds_the_chart_it_then_draws(
    tmp_path: Path,
) -> None:
    chat = Drawing(("plot", "c0"), ("plot", "c1"))
    first = {"id": "u0", "role": "user", "content": "draw"}
    opened = _verify(
        {"r0": {"streams": [await _posted(chat.server, [first], "r0")], "messages": [first]}},
        tmp_path,
    )
    held = [*opened["results"]["r0"]["messages"], _NEW]
    chat.shown.clear()
    chat.stored.clear()
    posted = [m for m in held if m["role"] != "activity"]
    running = asyncio.ensure_future(_posted(chat.server, posted))
    await chat.stored.wait()
    asked = len(chat.charts.asked)
    replay = asyncio.ensure_future(_replayed(chat.server))
    await chat.charts.asked_again(asked)
    chat.shown.set()

    await _judged(chat.server, held, await running, await replay, tmp_path)


async def _rejoined_on_a_later_turn(
    chat: Drawing, server: Any, live: bool, path: Path
) -> dict[str, list[tuple[str, Any]]]:
    """What clients hold on rejoining a turn that draws nothing, after one that drew ``c0``."""
    first = {"id": "u0", "role": "user", "content": "draw"}
    drew = {"streams": [await _posted(server, [first], "r0")], "messages": [first]}
    held = [*_verify({"r0": drew}, path)["results"]["r0"]["messages"], _NEW]
    posted = [m for m in held if m["role"] != "activity"]
    if live:
        chat.shown.clear()
    chat.stored.clear()
    running = asyncio.ensure_future(_posted(server, posted))
    await chat.stored.wait()
    if not live:
        await running
    asked = len(chat.charts.asked)
    replay = asyncio.ensure_future(_replayed(server))
    if live:
        await (asyncio.sleep(0.2) if server is not chat.server else chat.charts.asked_again(asked))
        assert not running.done()
        chat.shown.set()
    events = await replay
    await running
    clients = {"empty": [], "holds the thread": held}
    cases = {
        f"{name}, {when}": {"streams": [_sse(part)], "messages": holds}
        for name, holds in clients.items()
        for when, part in (("on opening", events[:2]), ("at the end", events))
    }
    results = _verify(cases, path)["results"]
    assert {name: r["error"] for name, r in results.items() if not r["ok"]} == {}
    return {
        name: [(m["role"], m.get("content") if m["role"] == "activity" else None) for m in r]
        for name, r in ((name, r["messages"]) for name, r in results.items())
    }


_TURN_ONE = ["user", "assistant", "tool", "activity", "assistant"]
_CLIENTS = [
    f"{c}, {w}" for c in ("empty", "holds the thread") for w in ("on opening", "at the end")
]


@pytest.mark.parametrize("live", [True, False], ids=["running", "ended"])
@pytest.mark.django_db(transaction=True)
async def test_a_chart_of_an_earlier_turn_shows_in_its_place_on_a_rejoin_of_a_later_one(
    live: bool, tmp_path: Path
) -> None:
    chat = Drawing(("plot", "c0"), ("look", "it"))

    seen = await _rejoined_on_a_later_turn(chat, chat.server, live, tmp_path)

    assert {name: [role for role, _ in held][:6] for name, held in seen.items()} == {
        name: [*_TURN_ONE, "user"] for name in _CLIENTS
    }
    charts = {name: [c for role, c in held if role == "activity"] for name, held in seen.items()}
    assert charts == {name: [{"points": 1}] for name in _CLIENTS}


@pytest.mark.parametrize("live", [True, False], ids=["running", "ended"])
@pytest.mark.django_db(transaction=True)
async def test_without_a_source_a_rejoin_of_a_later_turn_loses_an_earlier_turns_chart(
    live: bool, tmp_path: Path
) -> None:
    chat = Drawing(("plot", "c0"), ("look", "it"))

    seen = await _rejoined_on_a_later_turn(chat, chat.serve(None), live, tmp_path)

    assert {name: [role for role, _ in held][:5] for name, held in seen.items()} == {
        name: [*(role for role in _TURN_ONE if role != "activity"), "user"] for name in _CLIENTS
    }
    assert "activity" not in {role for held in seen.values() for role, _ in held}


class _Confirming(Drawing):
    """A chat whose first turn draws ``c0`` and asks the browser to confirm in one step.

    Each later step is a call of a tool that draws ``c0``; the answer after them is held back."""

    def __init__(self, tool: str, *later: str) -> None:
        super().__init__()
        self.speaking, self.answer = asyncio.Event(), asyncio.Event()
        args = json.dumps({"name": "c0"})
        first = DeltaToolCall(name=tool, json_args=args, tool_call_id="k0")
        asks = DeltaToolCall(name="confirm", json_args="{}", tool_call_id="k1")
        self._steps = [{0: first, 1: asks}]
        for n, name in enumerate(later, 2):
            self._steps.append({0: DeltaToolCall(name=name, json_args=args, tool_call_id=f"k{n}")})

    async def _stream(self, _messages: list[Any], _info: Any) -> Any:
        if self._steps:
            yield self._steps.pop(0)
            return
        yield "the"
        self.speaking.set()
        await self.answer.wait()
        yield "re"


_CONFIRM = {"name": "confirm", "description": "Ask first.", "parameters": {"type": "object"}}
_YES = {"id": "y1", "role": "tool", "toolCallId": "k1", "content": "yes"}


async def _rejoined_after_the_browser_answered(
    chat: _Confirming, server: Any, path: Path
) -> list[dict[str, Any]]:
    """Rejoins, while it is live, the run that goes on with the answer of the browser's tool."""
    first = {"id": "u0", "role": "user", "content": "draw"}
    asked_of = {"streams": [await _posted(server, [first], "r0", tools=[_CONFIRM])]}
    opened = _verify({"r0": asked_of | {"messages": [first]}}, path)
    held = [*opened["results"]["r0"]["messages"], _YES]
    posted = [m for m in held if m["role"] != "activity"]
    running = asyncio.ensure_future(_posted(server, posted, tools=[_CONFIRM]))
    await chat.speaking.wait()
    asked = len(chat.charts.asked)
    replay = asyncio.ensure_future(_replayed(server))
    await (asyncio.sleep(0.2) if server is not chat.server else chat.charts.asked_again(asked))
    assert not running.done()
    chat.answer.set()

    return await _judged(server, held, await running, await replay, path)


def _places(messages: list[dict[str, Any]]) -> list[tuple[str, str | None]]:
    """Each activity's id, with the call whose result it follows."""
    return [
        (m["id"], messages[at - 1].get("toolCallId"))
        for at, m in enumerate(messages)
        if m["role"] == "activity"
    ]


@pytest.mark.parametrize("later", [(), ("plot",)], ids=["draws nothing", "draws it again"])
@pytest.mark.django_db(transaction=True)
async def test_a_chart_drawn_beside_a_browser_tool_keeps_its_place_on_a_rejoin(
    later: tuple[str, ...], tmp_path: Path
) -> None:
    chat = _Confirming("plot", *later)

    due = await _rejoined_after_the_browser_answered(chat, chat.server, tmp_path)

    assert _places(due) == [("c0", "k0")]


@pytest.mark.django_db(transaction=True)
async def test_a_surface_drawn_beside_a_browser_tool_keeps_its_place_on_a_rejoin(
    tmp_path: Path,
) -> None:
    chat = _Confirming("paint")
    server = chat.serve(DrawnSurfaces(DefaultStepStore))

    due = await _rejoined_after_the_browser_answered(chat, server, tmp_path)

    assert _places(due) == [("a2ui-surface-k0", "k0")]


class _Series(Drawing):
    """A chat whose chart is a list of numbers, which a later turn patches or draws again."""

    def serve(self, source: Any) -> Any:
        tools = FunctionToolset([self.draw, self.add, self.swap, self.redraw])
        return _server(
            FunctionModel(stream_function=self._stream),
            self.run_store,
            toolsets=[tools],
            step_store=DefaultStepStore,
            thread_activity_source=source,
        )

    async def draw(self, ctx: RunContext[Any], name: str) -> ToolReturn:
        self.charts.drawn[name] = (str(ctx.tool_call_id), [1])
        return ToolReturn("drawn", metadata=[chart(name, [1])])

    async def add(self, name: str) -> ToolReturn:
        return self._patched(name, {"op": "add", "path": "/points/-", "value": 2})

    async def swap(self, name: str) -> ToolReturn:
        return self._patched(name, {"op": "replace", "path": "/points", "value": [1, 2]})

    async def redraw(self, name: str) -> ToolReturn:
        self._grown(name)
        return ToolReturn("drawn", metadata=[chart(name, [1, 2])])

    def _patched(self, name: str, operation: dict[str, Any]) -> ToolReturn:
        self._grown(name)
        patch = ActivityDeltaEvent(message_id=name, activity_type="chart", patch=[operation])
        return ToolReturn("patched", metadata=[patch])

    def _grown(self, name: str) -> None:
        call, _ = self.charts.drawn[name]
        self.charts.drawn[name] = (call, [1, 2])


async def _points_after_a_later_turn(tool: str, path: Path) -> dict[str, list[Any]]:
    """The points of each client: the one that watched the later turn, and two that rejoin it."""
    chat = _Series(("draw", "c0"), (tool, "c0"))
    held, stream = await two_turns(chat, chat.server)
    replay = _sse(await _replayed(chat.server))
    cases = {
        "watched": {"streams": [stream], "messages": held},
        "empty": {"streams": [replay], "messages": []},
        "holds the thread": {"streams": [replay], "messages": held},
    }
    results = _verify(cases, path)["results"]
    assert {name: r["error"] for name, r in results.items() if not r["ok"]} == {}
    return {
        name: [m["content"]["points"] for m in r["messages"] if m["role"] == "activity"]
        for name, r in results.items()
    }


@pytest.mark.django_db(transaction=True)
async def test_a_known_limit_an_add_patch_to_an_earlier_turns_chart_applies_twice_on_a_rejoin(
    tmp_path: Path,
) -> None:
    points = await _points_after_a_later_turn("add", tmp_path)

    assert points == {
        "watched": [[1, 2]],
        "empty": [[1, 2, 2]],
        "holds the thread": [[1, 2, 2]],
    }


@pytest.mark.parametrize("tool", ["swap", "redraw"], ids=["replace patch", "new snapshot"])
@pytest.mark.django_db(transaction=True)
async def test_an_earlier_turns_chart_that_is_replaced_ends_right_on_a_rejoin(
    tool: str, tmp_path: Path
) -> None:
    points = await _points_after_a_later_turn(tool, tmp_path)

    assert points == {name: [[1, 2]] for name in ("watched", "empty", "holds the thread")}
