from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore

from django_ag_ui import DrawnSurfaces
from tests.agent.test_a_replay_shows_what_the_source_returns import (
    SECOND_TURNS,
    Drawing,
    two_turns,
)
from tests.agent.test_a_run_logs_the_thread_it_began_on import _NEW, _posted, _replayed
from tests.agent.test_events_view import _factory, _route
from tests.agent.test_replay_against_client import (
    _sse,
    _verify,
    pytestmark,  # noqa: F401 - the same need for node and `npm ci`
)


async def _judged(
    server: Any, held: list[dict[str, Any]], stream: str, replay: list[dict[str, Any]], path: Path
) -> None:
    """Every client that rejoins holds what the one that watched the run does."""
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
