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
