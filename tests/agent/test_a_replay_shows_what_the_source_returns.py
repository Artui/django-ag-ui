from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from copy import deepcopy
from typing import Any

import pytest
from ag_ui.core import ActivityDeltaEvent, ActivitySnapshotEvent, Message, ToolMessage
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from pydantic_ai import RunContext
from pydantic_ai.messages import ToolReturn
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.toolsets import FunctionToolset

from django_ag_ui import DrawnSurfaces, ThreadActivity, a2ui_activity
from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.agent.apply_json_patch import apply_json_patch
from django_ag_ui.agent.replay_head import replay_head
from tests.agent.test_a_run_logs_the_thread_it_began_on import (
    _CHART,
    _EARLIER,
    _NEW,
    _ids,
    _opening,
    _posted,
    _replayed,
    _saved,
)
from tests.agent.test_events_view import _events, _factory, _route, _server
from tests.agent.test_reattach import _logged, _OtherUserFactory
from tests.agent.test_replay_head import (
    _asking,
    _call,
    _Client,
    _draw,
    _drawing,
    _result,
    _run,
    _said,
    _user,
)
from tests.stored_messages import load_messages, save_messages


def chart(chart_id: str, points: Any = 1) -> ActivitySnapshotEvent:
    return ActivitySnapshotEvent(
        message_id=chart_id, activity_type="chart", content={"points": points}
    )


class Charts:
    """A host's charts: each with the call that drew it, whose answer it is placed after."""

    def __init__(self) -> None:
        self.drawn: dict[str, tuple[str, Any]] = {}
        self.asked: list[tuple[str, list[str], Any]] = []

    async def asked_again(self, times: int) -> None:
        for _ in range(100):
            if len(self.asked) > times:
                return
            await asyncio.sleep(0.01)

    async def activities_for(
        self, thread_id: str, *, messages: Sequence[Message], request: Any
    ) -> list[ThreadActivity]:
        self.asked.append((thread_id, [m.id for m in messages], request))
        answers = {m.tool_call_id: m.id for m in messages if isinstance(m, ToolMessage)}
        return [
            ThreadActivity(chart(name, points), after_message_id=answers.get(call, call))
            for name, (call, points) in self.drawn.items()
        ]


class Drawing:
    """A chat whose turns each draw what their script says, then answer."""

    def __init__(self, *script: tuple[str, str]) -> None:
        self.charts = Charts()
        self.stored, self.shown = asyncio.Event(), asyncio.Event()
        self.shown.set()
        self._left = [*script]
        self._asked = True
        self.run_store = DefaultRunStore()
        self.server = self.serve(self.charts)

    def serve(self, source: Any) -> AGUIServer:
        tools = FunctionToolset([self.plot, self.move, self.paint, self.look])
        return _server(
            FunctionModel(stream_function=self._stream),
            self.run_store,
            toolsets=[tools],
            step_store=DefaultStepStore,
            thread_activity_source=source,
        )

    async def _stream(self, _messages: list[Any], _info: Any) -> Any:
        if self._asked:
            tool, name = self._left.pop(0)
            args = json.dumps({"name": name})
            yield {0: DeltaToolCall(name=tool, json_args=args, tool_call_id=f"k{len(self._left)}")}
        else:
            yield "there"
        self._asked = not self._asked

    async def plot(self, ctx: RunContext[Any], name: str) -> ToolReturn:
        points = len(self.charts.drawn) + 1
        call, _ = self.charts.drawn.get(name, (str(ctx.tool_call_id), None))
        self.charts.drawn[name] = (call, points)
        self.stored.set()
        await self.shown.wait()
        return ToolReturn("drawn", metadata=[chart(name, points)])

    async def move(self, name: str) -> ToolReturn:
        call, _ = self.charts.drawn[name]
        self.charts.drawn[name] = (call, 9)
        patch = [{"op": "replace", "path": "/points", "value": 9}]
        moved = ActivityDeltaEvent(message_id=name, activity_type="chart", patch=patch)
        return ToolReturn("moved", metadata=[moved])

    async def paint(self, ctx: RunContext[Any], name: str) -> ToolReturn:
        surface = a2ui_activity([{"title": name}], message_id=f"a2ui-surface-{ctx.tool_call_id}")
        return ToolReturn("painted", metadata=[surface])

    async def look(self, name: str) -> str:
        """Draws nothing."""
        self.stored.set()
        await self.shown.wait()
        return name


class _Patching(_Client):
    """The fold with what each activity is patched to."""

    def add(self, event: dict[str, Any]) -> None:
        super().add(event)
        if event["type"] == "ACTIVITY_DELTA" and (drawn := self.held(event["messageId"])):
            drawn["content"] = apply_json_patch(drawn["content"], event["patch"])


def watched(before: list[dict[str, Any]], stream: str) -> list[dict[str, Any]]:
    """What a client that held ``before`` holds once it has seen ``stream``."""
    client = _Patching(deepcopy(before))
    for event in _events(stream):
        client.add(event)
    return client.messages


def rejoined(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    client = _Patching(deepcopy(_opening(events)))
    for event in events[2:]:
        client.add(event)
    return client.messages


async def two_turns(chat: Drawing, server: AGUIServer) -> tuple[list[dict[str, Any]], str]:
    """The messages before the second turn's run, as its client holds them, and what it streams."""
    first = {"id": "u0", "role": "user", "content": "draw"}
    held = [*watched([first], await _posted(server, [first], "r0")), _NEW]
    posted = [m for m in held if m["role"] != "activity"]
    return held, await _posted(server, posted, "r1")


SECOND_TURNS = {
    "draws another": ("plot", "c1"),
    "draws the first again": ("plot", "c0"),
    "moves the first": ("move", "c0"),
}


@pytest.mark.parametrize("second", SECOND_TURNS)
@pytest.mark.django_db(transaction=True)
async def test_a_rejoin_shows_the_charts_of_both_turns_where_they_were_drawn(second: str) -> None:
    chat = Drawing(("plot", "c0"), SECOND_TURNS[second])
    held, stream = await two_turns(chat, chat.server)

    events = await _replayed(chat.server)

    assert "c0" not in _ids(await load_messages("t1"))
    assert "c0" in _ids(_opening(events))
    assert "c1" not in _ids(_opening(events))
    assert rejoined(events) == watched(held, stream)


@pytest.mark.django_db(transaction=True)
async def test_a_rejoin_shows_the_surfaces_of_both_turns_where_they_were_drawn() -> None:
    chat = Drawing(("paint", "one"), ("paint", "two"))
    server = chat.serve(DrawnSurfaces(DefaultStepStore))
    held, stream = await two_turns(chat, server)

    events = await _replayed(server)

    drawn = [m["id"] for m in rejoined(events) if m["role"] == "activity"]
    assert drawn == ["a2ui-surface-k1", "a2ui-surface-k0"]
    assert "a2ui-surface-k0" not in _ids(_opening(events))
    assert rejoined(events) == watched(held, stream)


@pytest.mark.parametrize("in_process", [True, False], ids=["live feed", "run store"])
@pytest.mark.django_db(transaction=True)
async def test_a_chart_a_live_run_has_stored_and_not_yet_shown_waits_for_its_event(
    in_process: bool,
) -> None:
    chat = Drawing(("plot", "c0"), ("plot", "c1"))
    first = {"id": "u0", "role": "user", "content": "draw"}
    held = [*watched([first], await _posted(chat.server, [first], "r0")), _NEW]
    chat.shown.clear()
    chat.stored.clear()
    posted = [m for m in held if m["role"] != "activity"]
    running = asyncio.ensure_future(_posted(chat.server, posted))
    await chat.stored.wait()
    await _logged(chat.run_store, _factory().get("/"), 4)
    asked = len(chat.charts.asked)
    reader = chat.server if in_process else chat.serve(chat.charts)
    replay = asyncio.ensure_future(_replayed(reader))
    await chat.charts.asked_again(asked)
    chat.shown.set()
    stream = await running

    events = await replay

    assert [name in _ids(_opening(events)) for name in ("c0", "c1")] == [True, False]
    assert rejoined(events) == watched(held, stream)


@pytest.mark.django_db(transaction=True)
async def test_a_deleted_threads_charts_do_not_come_back() -> None:
    chat = Drawing(("plot", "c0"), ("plot", "c1"))
    await two_turns(chat, chat.server)
    asked = len(chat.charts.asked)
    delete = _factory().delete("/agent/threads/t1/")
    await _route(chat.server, "thread")(delete, thread_id="t1")

    events = await _replayed(chat.server)

    assert _opening(events) == [_NEW]
    assert len(chat.charts.asked) == asked


@pytest.mark.django_db(transaction=True)
async def test_a_chart_of_a_thread_deleted_while_its_run_is_live_does_not_come_back() -> None:
    chat = Drawing(("plot", "c0"), ("plot", "c1"))
    first = {"id": "u0", "role": "user", "content": "draw"}
    held = [*watched([first], await _posted(chat.server, [first], "r0")), _NEW]
    chat.shown.clear()
    chat.stored.clear()
    posted = [m for m in held if m["role"] != "activity"]
    running = asyncio.ensure_future(_posted(chat.server, posted))
    await chat.stored.wait()
    delete = _factory().delete("/agent/threads/t1/")
    await _route(chat.server, "thread")(delete, thread_id="t1")
    replay = asyncio.ensure_future(_replayed(chat.server))
    await asyncio.sleep(0.1)
    chat.shown.set()
    await running

    assert "c0" not in _ids(_opening(await replay))


@pytest.mark.django_db(transaction=True)
async def test_the_source_is_asked_with_the_thread_the_replay_opens_with_and_for_its_owner() -> (
    None
):
    charts = Charts()
    server = _server(TestModel(), DefaultRunStore(), thread_activity_source=charts)
    await _posted(server, [*_EARLIER, _NEW])
    other = _OtherUserFactory().get("/x/", headers={"Accept": "text/event-stream"})

    refused = await _route(server, "thread_events")(other, thread_id="t1")
    opening = _opening(await _replayed(server))

    assert refused.status_code == 404
    [(thread_id, messages, request)] = charts.asked
    assert (thread_id, messages) == ("t1", _ids(opening))
    assert request.path.endswith("/threads/t1/events/")


@pytest.mark.django_db(transaction=True)
async def test_a_copy_in_the_logged_thread_takes_the_sources_version_in_place() -> None:
    charts = Charts()
    charts.drawn["c0"] = ("elsewhere", [5])
    server = _server(TestModel(), DefaultRunStore(), thread_activity_source=charts)
    await _saved([_EARLIER[0], _CHART, _EARLIER[1]])
    await _posted(server, [*_EARLIER, _NEW])

    opening = _opening(await _replayed(server))

    current = _CHART | {"content": {"points": [5]}}
    assert opening == [_EARLIER[0], current, _EARLIER[1], _NEW]


async def _raises() -> list[ThreadActivity]:
    raise RuntimeError("no charts today")


async def _returns_none() -> None:
    return None


@pytest.mark.parametrize("answer", [_raises, _returns_none], ids=["raises", "returns None"])
@pytest.mark.django_db(transaction=True)
async def test_a_source_that_fails_leaves_the_replay_without_its_charts(
    answer: Any, caplog: pytest.LogCaptureFixture
) -> None:
    class _Fails:
        async def activities_for(self, *_: Any, **__: Any) -> Any:
            return await answer()

    server = _server(TestModel(), DefaultRunStore(), thread_activity_source=_Fails())
    await _posted(server, [*_EARLIER, _NEW])

    events = await _replayed(server)

    assert _opening(events) == [*_EARLIER, _NEW]
    assert events[-1]["type"] == "RUN_FINISHED"
    assert "a replay of t1 has no pushed activities" in caplog.text


@pytest.mark.django_db(transaction=True)
async def test_an_emptied_thread_shows_the_charts_its_own_route_shows() -> None:
    charts = Charts()
    charts.drawn["c0"] = ("gone", [5])
    server = _server(TestModel(), DefaultRunStore(), thread_activity_source=charts)
    await _posted(server, [*_EARLIER, _NEW])
    await save_messages("t1", [])

    detail = await _route(server, "thread")(_factory().get("/agent/threads/t1/"), thread_id="t1")
    opening = _opening(await _replayed(server))

    assert _ids(json.loads(detail.content)["messages"]) == ["c0"]
    assert _ids(opening) == ["u1", "c0"]


_PATCH = {"type": "ACTIVITY_DELTA", "messageId": "c0", "activityType": "chart", "patch": []}
_THREAD = [_user("u0"), _asking("a0", "k0"), _result("r0", "k0"), _user("u1")]
_TURN = [_user("u1")]


@pytest.mark.parametrize("ended", [True, False], ids=["ended", "live"])
@pytest.mark.parametrize(
    ("event", "anchor", "opens"),
    [
        (None, "r0", ("r0", "r0")),
        (_draw("c0"), "r0", ("r0", "r0")),
        (None, None, ("u1", "u1")),
        (_draw("c0"), None, (None, None)),
        (_PATCH, None, ("u1", "u1")),
        (None, "the run's", ("u1", None)),
        (_draw("c0"), "the run's", (None, None)),
        (None, "u1", ("u1", None)),
        (_draw("c0"), "u1", (None, None)),
        (_draw("other"), "the run's", ("u1", None)),
    ],
)
def test_an_activity_opens_the_replay_unless_the_run_may_be_what_draws_it(
    event: dict[str, Any] | None, anchor: str | None, opens: tuple[Any, Any], ended: bool
) -> None:
    log = _run(*([event] if event else []), echoed=_TURN)
    pushed = [ThreadActivity(chart("c0"), after_message_id=anchor)]

    (_, snapshot), _ = replay_head(log, _THREAD, pushed, ended=ended)

    ids = _ids(snapshot["messages"])
    before = ids[ids.index("c0") - 1] if "c0" in ids else None
    assert before == opens[0 if ended else 1]


@pytest.mark.parametrize("event", [_PATCH, _draw("c0")], ids=["patched", "drawn again"])
def test_a_copy_the_run_writes_to_opens_as_the_run_found_it(event: dict[str, Any]) -> None:
    thread = [_user("u0"), _drawing("c0", {"points": 1}), _user("u1")]
    pushed = [ThreadActivity(chart("c0", 9), after_message_id="u0")]

    (_, snapshot), _ = replay_head(_run(event, echoed=_TURN), thread, pushed, ended=True)

    assert snapshot["messages"] == thread


def test_a_text_message_under_an_activitys_id_is_no_copy_of_it() -> None:
    thread = [_user("u0"), _said("a0"), _user("u1")]
    pushed = [ThreadActivity(chart("a0"), after_message_id="u0")]

    (_, snapshot), _ = replay_head(_run(_draw("a0"), echoed=_TURN), thread, pushed, ended=True)

    opened = [(m["id"], m["role"]) for m in snapshot["messages"]]
    assert opened == [("u0", "user"), ("a0", "activity"), ("a0", "assistant"), ("u1", "user")]


def test_a_surface_goes_with_the_call_whose_id_another_agent_takes() -> None:
    pushed = [ThreadActivity(chart("c0"), after_message_id="r0")]
    log = _run(_call("k0", subagentRunId="s"), _draw("c0"), echoed=_TURN)

    (_, snapshot), fold = replay_head(log, _THREAD, pushed, ended=True)

    assert _ids(snapshot["messages"]) == ["u0", "u1"]
    assert fold.messages == snapshot["messages"]


def test_an_activity_returned_twice_opens_once_in_its_first_place() -> None:
    pushed = [
        ThreadActivity(chart("c0", n), after_message_id=at) for n, at in ((1, "r0"), (2, "x"))
    ]

    (_, snapshot), _ = replay_head(_run(echoed=_TURN), _THREAD, pushed)

    assert _ids(snapshot["messages"]) == ["u0", "a0", "r0", "c0", "u1"]
    assert snapshot["messages"][3]["content"] == {"points": 2}
