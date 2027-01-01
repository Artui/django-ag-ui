from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
from ag_ui.core import ActivityDeltaEvent, ActivitySnapshotEvent, BaseEvent, Event
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic import TypeAdapter
from pydantic_ai.messages import ToolReturn
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.toolsets import FunctionToolset

from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.agent.outcome_agui_adapter import OutcomeAGUIAdapter
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.agent.test_a_run_logs_the_thread_it_began_on import (
    _CHART,
    _EARLIER,
    _NEW,
    _ids,
    _log,
    _opening,
    _posted,
    _replayed,
    _saved,
)
from tests.agent.test_events_view import (
    _body,
    _drain,
    _factory,
    _Gate,
    _get,
    _route,
    _server,
    _settled,
    _started,
)
from tests.agent.test_reattach import _logged
from tests.agent.test_replay_head import _Client, _says
from tests.delete_only_the_conversation import delete_only_the_conversation
from tests.stored_messages import load_messages, save_messages


class _SavesNothing(DefaultConversationStore):
    async def save(self, *_: Any, **__: Any) -> None:
        raise RuntimeError("no room")

    save_existing = save


def _mount(conversations: Any) -> AGUIServer:
    return AGUIServer(
        ToolRegistry(),
        model=TestModel(custom_output_text="hello there"),
        csrf_exempt=True,
        conversation_store=conversations,
        run_store=DefaultRunStore(),
        config=build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=300),
    )


async def _page(server: AGUIServer) -> str:
    return (await _get(server, "?after=0")).content.decode()


@pytest.mark.django_db(transaction=True)
async def test_a_deleted_threads_earlier_turns_are_replayed_to_nobody() -> None:
    server = _server(TestModel(custom_output_text="hello there"), DefaultRunStore())
    await _saved([_CHART, *_EARLIER])
    await _posted(server, [*_EARLIER, _NEW])

    await delete_only_the_conversation()
    events, page = await _replayed(server), await _page(server)

    assert _opening(events) == [_NEW]
    assert events[-1]["type"] == "RUN_FINISHED"
    assert [text in json.dumps(events) for text in ("before", "answered")] == [False, False]
    assert [text in page for text in ("before", "answered")] == [False, False]


@pytest.mark.django_db(transaction=True)
async def test_a_thread_deleted_through_the_default_store_replays_nothing() -> None:
    server = _server(TestModel(custom_output_text="hello there"), DefaultRunStore())
    await _posted(server, [_NEW])
    delete = _factory().delete("/agent/threads/t1/")
    assert "hello" in await _page(server)

    deleted = await _route(server, "thread")(delete, thread_id="t1")

    assert (deleted.status_code, json.loads(await _page(server))["events"]) == (204, [])
    [event] = await _replayed(server)
    assert (event["type"], event["message"]) == ("RUN_ERROR", "the run ended without finishing")


@pytest.mark.django_db(transaction=True)
async def test_a_run_whose_save_failed_replays_its_own_turn() -> None:
    server = _mount(_SavesNothing())
    await _posted(server, [*_EARLIER, _NEW])

    events = await _replayed(server)

    assert _opening(events) == [_NEW]
    assert "hello" in json.dumps(events)


@pytest.mark.django_db(transaction=True)
async def test_a_run_whose_save_failed_replays_after_the_row_it_began_on() -> None:
    server = _mount(_SavesNothing())
    await _saved(_EARLIER)
    await _posted(server, [*_EARLIER, _NEW])

    assert _opening(await _replayed(server)) == [*_EARLIER, _NEW]


@pytest.mark.django_db(transaction=True)
async def test_a_mount_that_stores_no_conversation_replays_the_whole_thread_posted() -> None:
    server = _mount(None)
    await _posted(server, [*_EARLIER, _NEW])

    assert _opening(await _replayed(server)) == [*_EARLIER, _NEW]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("row", [None, [{**_EARLIER[0], "content": "old"}]], ids=["none", "older"])
async def test_a_live_run_replays_the_thread_posted_whatever_its_row_holds(row: Any) -> None:
    gate, run_store = _Gate(), DefaultRunStore()
    server = _server(gate.model(), run_store)
    if row is not None:
        await _saved(row)
    body = json.loads(_body("r1")) | {"messages": [*_EARLIER, _NEW]}
    request = _factory().post("/agent/", data=json.dumps(body), content_type="application/json")
    stream = await _started(await _route(server, "endpoint")(request))
    # Elsewhere, so from the run store and not from the feed of the process that runs it.
    following = [
        asyncio.ensure_future(_replayed(one)) for one in (server, _server(TestModel(), run_store))
    ]
    await asyncio.sleep(0.1)

    gate.release.set()
    async for _ in stream:
        pass
    await _settled(run_store, request)

    for replay in following:
        assert _opening(await replay) == [*_EARLIER, _NEW]


@pytest.mark.django_db(transaction=True)
async def test_a_message_edited_in_a_finished_runs_row_replays_as_edited() -> None:
    server = _server(TestModel(), DefaultRunStore())
    await _posted(server, [*_EARLIER, _NEW])
    edits = {"u0": "[removed]", "a0": "[redacted]", "u1": "hello"}
    row = [m | {"content": edits.get(m["id"], m["content"])} for m in await load_messages("t1")]
    await save_messages("t1", row)

    events = await _replayed(server)

    assert [m["content"] for m in _opening(events)] == ["[removed]", "[redacted]", "hello"]
    assert [text in json.dumps(events) for text in ("before", "answered")] == [False, False]


@pytest.mark.django_db(transaction=True)
async def test_a_thread_whose_row_names_an_answer_otherwise_replays_as_its_row_has_it() -> None:
    options = {"step_store": DefaultStepStore, "run_store": DefaultRunStore()}
    server = _server(TestModel(custom_output_text="yes"), **options)
    await _posted(server, [_EARLIER[0]], "r0")
    posted = [_EARLIER[0], {"id": "own", "role": "assistant", "content": "yes"}, _NEW]
    body = json.loads(_body("r1")) | {"messages": posted}
    request = _factory().post("/agent/", data=json.dumps(body), content_type="application/json")
    await _drain(await _route(server, "resume")(request, resume_from="r0"))

    row = await load_messages("t1")
    assert "own" not in _ids(row)
    assert _opening(await _replayed(server)) == row[:3]


_ASIDE = [
    {"id": "u5", "role": "user", "content": "never mind"},
    {"id": "g0", "role": "reasoning", "content": "a passing thought"},
]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("removed", "opening"),
    [({"u5", "g0"}, ["u0", "a0", "u1"]), (None, ["u1"])],
    ids=["the prompt and its thought", "the thread emptied"],
)
async def test_a_removed_thought_a_prompt_follows_does_not_come_back(
    removed: set[str] | None, opening: list[str]
) -> None:
    server = _server(TestModel(), DefaultRunStore())
    await _posted(server, [*_EARLIER, *_ASIDE, _NEW])
    row = await load_messages("t1")
    assert "g0" in _ids(row)
    logged = await _log()
    await save_messages("t1", [] if removed is None else [m for m in row if m["id"] not in removed])

    assert _ids(_opening(await _replayed(server))) == opening
    assert await _log() == logged


@pytest.mark.django_db(transaction=True)
async def test_a_drawing_that_began_an_emptied_thread_does_not_come_back() -> None:
    server = _server(TestModel(), DefaultRunStore())
    await _posted(server, [_CHART, *_EARLIER, _NEW])
    await save_messages("t1", [])

    assert _opening(await _replayed(server)) == [_NEW]


@pytest.mark.django_db(transaction=True)
async def test_a_drawing_a_host_adds_to_the_thread_does_not_show() -> None:
    server = _server(TestModel(), DefaultRunStore())
    await _posted(server, [*_EARLIER, _NEW])
    await save_messages("t1", [*await load_messages("t1"), _CHART])

    assert _opening(await _replayed(server)) == [*_EARLIER, _NEW]


NAMELESS = {"role": "assistant", "content": "added by the host"}
_NAMELESS_DRAWING = {"role": "activity", "activityType": "chart", "content": {}}


@pytest.mark.parametrize(
    "added",
    [[NAMELESS], [NAMELESS | {"id": None}], [NAMELESS, _NAMELESS_DRAWING]],
    ids=["no id", "a null id", "a drawing after it"],
)
@pytest.mark.django_db(transaction=True)
async def test_a_message_a_host_adds_without_an_id_replays_under_one_of_its_own(
    added: list[dict[str, Any]],
) -> None:
    server = _server(TestModel(), DefaultRunStore())
    await _posted(server, [*_EARLIER, _NEW])
    row = await load_messages("t1")
    await save_messages("t1", [*row, *added])

    opening, again = _opening(await _replayed(server)), _opening(await _replayed(server))

    made = [f"t1-{len(row) + at}" for at in range(len(added))]
    assert again == opening
    assert [m.get("id") for m in opening[-len(added) :]] == made
    assert opening[-len(added)] == NAMELESS | {"id": made[0]}


@pytest.mark.django_db(transaction=True)
async def test_a_message_without_an_id_is_given_none_the_thread_holds() -> None:
    server = _server(TestModel(), DefaultRunStore())
    await _posted(server, [*_EARLIER, _NEW])
    row = await load_messages("t1")
    made = f"t1-{len(row)}"
    own = {"role": "assistant", "content": "the host's own"}
    theirs = [own | {"id": made}, own | {"id": f"{made}-"}]
    await save_messages("t1", [*row, NAMELESS, *theirs])

    opening = _opening(await _replayed(server))

    assert opening[-3:] == [NAMELESS | {"id": f"{made}--"}, *theirs]


_CALLED_FROM_A_PROMPT = [
    {"type": "RUN_STARTED", "threadId": "t1", "runId": "r1"},
    {"type": "TOOL_CALL_START", "toolCallId": "k1", "toolCallName": "ask", "parentMessageId": "u1"},
    {"type": "TOOL_CALL_START", "toolCallId": "k2", "toolCallName": "ask", "parentMessageId": "a0"},
    {"type": "RUN_FINISHED", "threadId": "t1", "runId": "r1"},
]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("in_process", [True, False], ids=["live feed", "run store"])
async def test_a_call_that_names_a_prompt_reaches_a_live_reader_with_no_parent(
    in_process: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    joined = asyncio.Event()

    async def recorded(*_: Any, **__: Any) -> AsyncIterator[BaseEvent]:
        first, *rest = TypeAdapter(list[Event]).validate_python(_CALLED_FROM_A_PROMPT)
        yield first
        await joined.wait()
        for event in rest:
            yield event

    monkeypatch.setattr(OutcomeAGUIAdapter, "transform_stream", recorded)
    run_store = DefaultRunStore()
    server = _server(TestModel(), run_store)
    running = asyncio.ensure_future(_posted(server, [*_EARLIER, _NEW]))
    await _logged(run_store, _factory().get("/"), 2)
    reader = server if in_process else _server(TestModel(), run_store)
    replay = asyncio.ensure_future(_replayed(reader))
    await asyncio.sleep(0.1)
    joined.set()
    await running

    calls = [e for e in await replay if e["type"] == "TOOL_CALL_START"]

    assert [call.get("parentMessageId") for call in calls] == [None, "a0"]


@pytest.mark.django_db(transaction=True)
async def test_calls_answered_past_a_later_prompt_replay_as_their_row_holds_them() -> None:
    script = [["k11", "k10"], "second", "third"]

    async def speaks(_messages: list[Any], _info: Any) -> Any:
        said = script.pop(0)
        if isinstance(said, str):
            yield said
        else:
            for at, call in enumerate(said):
                yield {at: DeltaToolCall(name="ask", json_args='{"q":1}', tool_call_id=call)}

    ask = {"name": "ask", "description": "Ask.", "parameters": {"type": "object"}}
    server = _server(FunctionModel(stream_function=speaks), DefaultRunStore())
    answers = [
        {"id": f"t-{call}", "role": "tool", "toolCallId": call, "content": f"to {call}"}
        for call in ("k11", "k10")
    ]
    held: list[dict[str, Any]] = []
    # A client posts an answer beside its call, wherever the thread has got to since.
    for turn, late in enumerate([[], [], answers]):
        prompt = {"id": f"u{turn}", "role": "user", "content": f"ask {turn}"}
        await _posted(server, [*held[:2], *late, *held[2:], prompt], f"r{turn}", tools=[ask])
        events = await _replayed(server)
        client = _Client(_opening(events))
        for event in events[2:]:
            client.add(event)
        held = client.messages
        assert _says(held) == _says(await load_messages("t1")), turn

    said = [message[2] for message in _says(held)]
    assert said == ["ask 0", "", "to k11", "to k10", "ask 1", "second", "ask 2", "third"]
    assert _says(held)[1][3:] == (("k11", '{"q":1}'), ("k10", '{"q":1}'))


def _nest(depth: int) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for _ in range(depth):
        value = {"a": value}
    return value


@pytest.mark.django_db(transaction=True)
async def test_a_run_drawing_ever_deeper_content_replays_to_its_end() -> None:
    tools = FunctionToolset()

    @tools.tool_plain
    def draw() -> ToolReturn:
        """Draw."""
        drawn = ActivitySnapshotEvent(message_id="c1", activity_type="deep", content=_nest(200))
        deltas = [
            ActivityDeltaEvent(
                message_id="c1",
                activity_type="deep",
                patch=[{"op": "add", "path": "/a" * (200 * k) + "/a", "value": _nest(199)}],
            )
            for k in (1, 2, 3)
        ]
        return ToolReturn(return_value="ok", metadata=[drawn, *deltas])

    turns = {"n": 0}

    async def stream_fn(messages: list, info: Any) -> Any:
        turns["n"] += 1
        if turns["n"] == 1:
            yield {0: DeltaToolCall(name="draw", json_args="{}", tool_call_id="k1")}
        else:
            yield "done"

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
    await _posted(server, [_NEW])

    events = await _replayed(server)

    assert sum(e["type"] == "ACTIVITY_DELTA" for e in events) == 3
    assert events[-1]["type"] == "RUN_FINISHED"
