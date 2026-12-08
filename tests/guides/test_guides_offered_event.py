from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
from ag_ui.core import BaseEvent, CustomEvent, EventType, RunStartedEvent
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.guides import Guide
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.ui.ag_ui import AGUIAdapter

from django_ag_ui import GUIDES_OFFERED_EVENT_NAME, AGUIServer
from django_ag_ui.agent.announce_guides_offered import announce_guides_offered
from tests.authed_request_factory import AuthedAsyncRequestFactory, AuthedRequestFactory
from tests.guides.test_guide_visible_and_kept import _events, _load, _resent
from tests.guides.test_guides_through_the_view import (
    _AGENDA,
    _DRAG,
    _WEEK,
    _body,
    _run,
    _Seen,
    _server,
)
from tests.persistence.test_thread_status import _route

_TIPS = Guide("tips", "General tips.", "Answer in one line.")
_SECRET = Guide("secret", "Hidden from this caller.", "Never say this.")


def _offered(stream: str) -> list[dict[str, Any]]:
    return [
        event
        for event in _events(stream)
        if event["type"] == "CUSTOM" and event["name"] == GUIDES_OFFERED_EVENT_NAME
    ]


async def test_one_event_right_after_run_started_names_loaded_and_catalog_in_order() -> None:
    stream = await _run(_server(_Seen(), _TIPS, _WEEK), _body("week"))
    types = [event["type"] for event in _events(stream)]
    (event,) = _offered(stream)
    assert event["value"] == {"names": ["tips", "week-first"]}
    assert types[:2] == ["RUN_STARTED", "CUSTOM"]
    assert types.index("CUSTOM") < types.index("TEXT_MESSAGE_START")


async def test_a_guide_withheld_by_caller_tool_or_route_is_not_named() -> None:
    server = _server(
        _Seen(), _AGENDA, _DRAG, _SECRET, _TIPS, guide_visible=lambda _r, g: g is not _SECRET
    )
    stream = await _run(server, _body("week"))
    (event,) = _offered(stream)
    assert event["value"] == {"names": ["tips"]}
    assert "secret" not in stream and "Never say this." not in stream


async def test_a_kept_guide_is_named_on_the_next_route() -> None:
    seen = _Seen(_load("agenda-tips"))
    server = _server(seen, _WEEK, _AGENDA)
    first = await _run(server, _body("agenda"))
    second = await _run(server, _body("week", messages=_resent(first, "Now?"), run_id="r2"))
    assert _offered(second)[0]["value"] == {"names": ["week-first", "agenda-tips"]}


@pytest.mark.parametrize("guides", [(), (_AGENDA, _DRAG)], ids=["no-guides", "all-withheld"])
async def test_no_event_when_no_guide_is_offered(guides: tuple[Guide, ...]) -> None:
    stream = await _run(_server(_Seen(), *guides), _body("week"))
    assert "RUN_FINISHED" in stream
    assert not _offered(stream)


@pytest.mark.django_db(transaction=True)
async def test_the_run_log_replays_the_event_and_the_thread_read_strips_its_record() -> None:
    seen = _Seen(DeltaToolCall(name="load_capability", json_args='{"id": "tips"}'))
    server = AGUIServer(
        ToolRegistry(),
        model=FunctionModel(stream_function=seen),
        csrf_exempt=True,
        conversation_store=DefaultConversationStore(),
        run_store=DefaultRunStore(),
        guides=[_WEEK, _TIPS],
    )
    await _run(server, _body("week"))
    request = AuthedAsyncRequestFactory().get("/agent/threads/t1/events/")
    page = json.loads((await _route(server, "thread_events")(request, thread_id="t1")).content)
    replayed = [e["event"] for e in page["events"] if e["event"]["type"] == "CUSTOM"]
    assert [e["value"] for e in replayed if e["name"] == GUIDES_OFFERED_EVENT_NAME] == [
        {"names": ["week-first", "tips"]}
    ]
    thread = AuthedAsyncRequestFactory().get("/agent/threads/t1/")
    history = (await _route(server, "thread")(thread, thread_id="t1")).content.decode()
    assert "Capability 'tips' loaded" in history
    assert GUIDES_OFFERED_EVENT_NAME not in history
    assert "Answer in one line." not in json.dumps(page)


async def test_the_stage_announces_after_run_started_not_after_the_first_event() -> None:
    async def stream() -> AsyncIterator[BaseEvent]:
        yield CustomEvent(name="earlier", value=None)
        yield RunStartedEvent(thread_id="t1", run_id="r1")
        yield RunStartedEvent(thread_id="t1", run_id="r1")

    seen = [event async for event in announce_guides_offered(stream(), ["tips"])]
    assert [getattr(e, "name", e.type) for e in seen] == [
        "earlier",
        EventType.RUN_STARTED,
        GUIDES_OFFERED_EVENT_NAME,
        EventType.RUN_STARTED,
    ]


def _stored_server(seen: Any, *guides: Guide, **kwargs: Any) -> AGUIServer:
    return AGUIServer(
        ToolRegistry(),
        model=FunctionModel(stream_function=seen),
        csrf_exempt=True,
        conversation_store=DefaultConversationStore(),
        guides=guides,
        **kwargs,
    )


async def _thread(server: AGUIServer) -> dict[str, Any]:
    request = AuthedAsyncRequestFactory().get("/agent/threads/t1/")
    return json.loads((await _route(server, "thread")(request, thread_id="t1")).content)


@pytest.mark.django_db(transaction=True)
async def test_the_thread_read_returns_the_union_of_its_runs_offered_guides() -> None:
    seen = _Seen(_load("agenda-tips"))
    server = _stored_server(
        seen, _WEEK, _AGENDA, _SECRET, guide_visible=lambda _r, g: g is not _SECRET
    )
    await _run(server, _body("agenda"))
    for run_id, route in (("r2", "week"), ("r3", "agenda")):
        asked = {"id": f"u-{run_id}", "role": "user", "content": "Now?"}
        reloaded = [*(await _thread(server))["messages"], asked]
        await _run(server, _body(route, messages=reloaded, run_id=run_id))
    thread = await _thread(server)
    assert thread["guides_offered"] == ["agenda-tips", "week-first"]
    assert GUIDES_OFFERED_EVENT_NAME not in json.dumps(thread["messages"])
    assert "secret" not in json.dumps(thread)


@pytest.mark.django_db(transaction=True)
async def test_a_thread_whose_runs_offered_no_guide_reads_an_empty_list() -> None:
    server = _stored_server(_Seen(), _AGENDA)
    await _run(server, _body("week"))
    assert (await _thread(server))["guides_offered"] == []


@pytest.mark.django_db(transaction=True)
async def test_a_failed_run_still_records_its_offered_guides() -> None:
    async def fails(messages: Any, info: Any) -> AsyncIterator[str]:
        raise RuntimeError("provider down")
        yield ""

    server = _stored_server(fails, _WEEK)
    stream = await _run(server, _body("week"))
    assert "RUN_ERROR" in stream
    assert (await _thread(server))["guides_offered"] == ["week-first"]


@pytest.mark.django_db(transaction=True)
async def test_a_client_that_posts_its_own_activities_keeps_the_threads_offered_guides() -> None:
    server = _stored_server(_Seen(), _WEEK)
    await _run(server, _body("week"))
    mine = {"id": "act1", "role": "activity", "activityType": "mcp-apps", "content": {}}
    asked = {"id": "u2", "role": "user", "content": "Now?"}
    posted = [*(await _thread(server))["messages"], mine, asked]
    second = await _run(server, _body("agenda", messages=posted, run_id="r2"))
    assert not _offered(second)
    assert (await _thread(server))["guides_offered"] == ["week-first"]


async def _raw(request_path: str = "/agent/") -> list[dict[str, Any]]:
    request = AuthedAsyncRequestFactory().get(request_path)
    stored = await DefaultConversationStore().load("t1", request=request)
    assert stored is not None
    return stored.messages


@pytest.mark.django_db(transaction=True)
async def test_the_stored_record_never_holds_a_withheld_name_and_never_reaches_the_model() -> None:
    seen = _Seen()
    server = _stored_server(seen, _WEEK, _SECRET, guide_visible=lambda _r, g: g is not _SECRET)
    await _run(server, _body("week"))
    stored = await _raw()
    (record,) = [m for m in stored if m.get("activityType") == GUIDES_OFFERED_EVENT_NAME]
    assert record["content"] == {"names": ["week-first"]}
    assert "secret" not in json.dumps(stored) and "Never say this." not in json.dumps(stored)
    asked = {"id": "u2", "role": "user", "content": "Now?"}
    await _run(server, _body("week", messages=[*stored, asked], run_id="r2"))
    parts = repr([message.parts for message in seen.messages[-1]])
    assert "Now?" in parts
    assert GUIDES_OFFERED_EVENT_NAME not in parts and "'names'" not in parts


def _forged(*names: str) -> dict[str, Any]:
    content = {"names": list(names)}
    return {
        "id": "x",
        "role": "activity",
        "activityType": GUIDES_OFFERED_EVENT_NAME,
        "content": content,
    }


def _records(stored: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [m for m in stored if m.get("activityType") == GUIDES_OFFERED_EVENT_NAME]


@pytest.mark.django_db(transaction=True)
async def test_a_record_the_client_posts_is_never_believed() -> None:
    server = _stored_server(_Seen(), _WEEK, _SECRET, guide_visible=lambda _r, g: g is not _SECRET)
    asked = {"id": "u1", "role": "user", "content": "hi"}
    await _run(server, _body("week", messages=[_forged("secret", "<b>"), asked]))
    assert (await _thread(server))["guides_offered"] == ["week-first"]
    assert "secret" not in json.dumps(await _raw())


async def _stream(response: Any) -> str:
    chunks = [c if isinstance(c, str) else c.decode() async for c in response.streaming_content]
    return "".join(chunks)


@pytest.mark.django_db(transaction=True)
async def test_a_resumed_run_keeps_one_record_without_repeats_or_forged_names() -> None:
    seen = _Seen()
    server = _stored_server(
        seen, _WEEK, _AGENDA, run_store=DefaultRunStore(), step_store=DefaultStepStore
    )
    await _run(server, _body("week"))
    asked = [_forged("forged"), {"id": "u2", "role": "user", "content": "Now?"}]
    body = _body("week", messages=asked, run_id="r2")
    request = AuthedRequestFactory().post("/agent/", data=body, content_type="application/json")
    assert "RUN_FINISHED" in await _stream(await server._view(request, resume_from="r1"))
    (record,) = _records(await _raw())
    assert record["content"] == {"names": ["week-first"]}
    assert "'names'" not in repr([message.parts for message in seen.messages[-1]])


@pytest.mark.django_db(transaction=True)
async def test_headless_runs_on_one_thread_keep_one_record_of_their_union() -> None:
    server = _stored_server(_Seen(), _WEEK, _AGENDA, run_store=DefaultRunStore())
    request = AuthedAsyncRequestFactory().post("/agent/", data=b"", content_type="text/plain")
    for run_id, route in (("r1", "week"), ("r2", "agenda")):
        run_input = AGUIAdapter.build_run_input(_body(route, run_id=run_id))
        turn = [m.model_copy(update={"id": f"u-{run_id}"}) for m in run_input.messages]
        owner = await server.start_headless(
            request, run_input.model_copy(update={"messages": turn}), timeout=30
        )
        await owner.wait()
    (record,) = _records(await _raw())
    assert record["content"] == {"names": ["week-first", "agenda-tips"]}


@pytest.mark.django_db(transaction=True)
async def test_the_reconnect_snapshot_never_carries_the_record() -> None:
    server = _stored_server(_Seen(), _WEEK, run_store=DefaultRunStore())
    await _run(server, _body("week"))
    accept = {"Accept": "text/event-stream"}
    request = AuthedAsyncRequestFactory().get("/agent/threads/t1/events/", headers=accept)
    text = await _stream(await _route(server, "thread_events")(request, thread_id="t1"))
    (snapshot,) = [line for line in text.splitlines() if "MESSAGES_SNAPSHOT" in line]
    assert '"role":"user"' in snapshot.replace(" ", "")
    assert GUIDES_OFFERED_EVENT_NAME not in snapshot
