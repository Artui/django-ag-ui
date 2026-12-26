from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from ag_ui.core import RunErrorEvent, RunFinishedEvent, RunStartedEvent
from django.http import HttpRequest
from django.test import AsyncRequestFactory
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_inbound_queue import DefaultInboundQueue
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models import StoredRunEvent
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai import CancellationToken
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.ui.ag_ui._utils import FILE_ACTIVITY_TYPE

from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.agent.guides_offered import GUIDES_OFFERED_EVENT_NAME
from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from django_ag_ui.agent.live_feed import LiveFeed
from django_ag_ui.agent.run_owner import RunOwner
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.constants import SENT_BY_TOOL_FIELD
from tests.agent import test_headless_runner as headless
from tests.agent import test_queued_browser_start as queued_start
from tests.agent.test_child_session_browser_turn import _LINEAGE, _PARENT
from tests.agent.test_events_view import (
    _SSE,
    _body,
    _drain,
    _events,
    _factory,
    _Gate,
    _get,
    _route,
    _server,
    _settled,
    _started,
)
from tests.agent.test_reattach import _OtherUserFactory
from tests.agent.test_run_owner import _events as _yields
from tests.agent.test_run_owner import _Store as RecordingStore
from tests.authed_request_factory import authenticated_user
from tests.stored_messages import load_messages, save_messages

pytestmark = pytest.mark.django_db(transaction=True)

_KEPT = "ag_ui.thread_before_run"
_BYTES = "cGl4ZWxz"
_EARLIER = [
    {"id": "u0", "role": "user", "content": "before"},
    {"id": "a0", "role": "assistant", "content": "answered"},
]
_CHART = {"id": "c0", "role": "activity", "activityType": "chart", "content": {"points": [1]}}
_SENT_BY_A_TOOL = {
    "id": "n0",
    "role": "assistant",
    "content": "working",
    "metadata": {SENT_BY_TOOL_FIELD: True},
}
_NEW = {"id": "u1", "role": "user", "content": "hi"}


def _user(message_id: str, *parts: Any) -> dict[str, Any]:
    return {"id": message_id, "role": "user", "content": list(parts)}


def _image(data: str = _BYTES) -> dict[str, Any]:
    source = {"type": "data", "value": data, "mimeType": "image/png"}
    return {"type": "image", "source": source}


_SEE = {"type": "text", "text": "see this"}


async def _posted(
    server: AGUIServer, messages: list[dict[str, Any]], run_id: str = "r1", **more: Any
) -> str:
    body = json.loads(_body(run_id)) | {"messages": messages} | more
    request = _factory().post("/agent/", data=json.dumps(body), content_type="application/json")
    return await _drain(await _route(server, "endpoint")(request))


async def _saved(messages: list[dict[str, Any]], **more: Any) -> None:
    thread = Conversation(thread_id="t1", messages=messages, **more)
    await DefaultConversationStore().save(thread, request=_factory().get("/"))


async def _log(run_id: str = "r1", request: Any = None) -> list[dict[str, Any]]:
    log = await DefaultRunStore().read(run_id, request=request or _factory().get("/"))
    return [entry.event for entry in log]


def _kept(log: list[dict[str, Any]]) -> list[dict[str, Any]]:
    [entry] = [event for event in log if event.get("name") == _KEPT]
    return entry["value"]["messages"]


async def _replayed(server: AGUIServer) -> list[dict[str, Any]]:
    return _events(await _drain(await _get(server, "?after=0", **_SSE)))


def _opening(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    assert [e["type"] for e in events[:2]] == ["RUN_STARTED", "MESSAGES_SNAPSHOT"]
    return events[1]["messages"]


def _ids(messages: list[dict[str, Any]]) -> list[str]:
    return [m["id"] for m in messages]


async def test_a_replay_opens_with_the_drawings_only_the_row_held() -> None:
    server = _server(TestModel(), DefaultRunStore())
    await _saved([*_EARLIER, _CHART])
    await _posted(server, [*_EARLIER, _NEW])

    assert _opening(await _replayed(server)) == [*_EARLIER, _CHART, _NEW]


async def test_a_run_posted_only_its_new_turn_logs_the_whole_thread_the_server_holds() -> None:
    options = {"step_store": DefaultStepStore, "run_store": DefaultRunStore()}
    server = _server(TestModel(custom_output_text="yes"), **options)
    patterns, _, _ = server.urls
    await _posted(server, [_EARLIER[0]], "r0")
    first = await load_messages("t1")
    body = json.loads(_body("r1")) | {"messages": [_NEW]}
    request = _factory().post("/agent/", data=json.dumps(body), content_type="application/json")
    resume = next(p.callback for p in patterns if p.name == "resume")

    await _drain(await resume(request, resume_from="r0"))

    assert _ids(first)[0] == "u0"
    assert _kept(await _log()) == [*first, _NEW]
    assert _ids(await load_messages("t1"))[:-1] == [*_ids(first), "u1"]


async def _resumed(
    row: list[dict[str, Any]] | None, posted: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """What a resume of a run that answered ``u0`` logs, the row since turned to ``row``."""
    options = {"step_store": DefaultStepStore, "run_store": DefaultRunStore()}
    server = _server(TestModel(custom_output_text="yes"), **options)
    await _posted(server, [_EARLIER[0]], "r0")
    if row is not None:
        await save_messages("t1", row)
    body = json.loads(_body("r1")) | {"messages": posted}
    request = _factory().post("/agent/", data=json.dumps(body), content_type="application/json")
    await _drain(await _route(server, "resume")(request, resume_from="r0"))
    return _kept(await _log())


async def test_the_whole_thread_posted_to_a_resume_is_logged_as_the_client_named_it() -> None:
    row = [_CHART, *_EARLIER]
    renamed = _EARLIER[1] | {"id": "the-clients-own-id"}

    kept = await _resumed(row, [_EARLIER[0], renamed, _NEW])

    assert _ids(kept) == ["c0", "u0", "the-clients-own-id", "u1"]


async def test_a_thread_posted_whole_to_a_row_of_only_drawings_is_logged_as_posted() -> None:
    renamed = _EARLIER[1] | {"id": "the-clients-own-id"}

    kept = await _resumed([_CHART], [_EARLIER[0], renamed, _NEW])

    assert _ids(kept) == ["c0", "u0", "the-clients-own-id", "u1"]


async def test_the_end_of_a_thread_posted_to_a_resume_is_logged_with_what_came_before() -> None:
    said = {"id": "a1", "role": "assistant", "content": "yes"}

    kept = await _resumed([*_EARLIER, _NEW, said], [said, _NEW | {"id": "u2"}])

    assert "u0" in _ids(kept)


@pytest.mark.parametrize("ahead", [[], [_SENT_BY_A_TOOL]], ids=["alone", "past a tool's message"])
async def test_a_new_turn_posted_to_a_row_of_only_drawings_is_logged_after_the_steps_held(
    ahead: list[dict[str, Any]],
) -> None:
    kept = await _resumed([_CHART], [*ahead, _NEW])

    assert [m["content"] for m in kept] == ["before", "yes", "hi"]
    assert kept == (await load_messages("t1"))[:-1]


async def test_the_bytes_of_a_file_are_never_logged_and_come_back_from_the_row() -> None:
    config = build_ag_ui_config(
        heartbeat_seconds=0, run_timeout_seconds=300, preserve_file_data=True
    )
    server = _server(TestModel(), DefaultRunStore(), config=config)
    shown, only = _user("u1", _SEE, _image()), _user("u2", _image())
    made = {
        "id": "f1",
        "role": "activity",
        "activityType": FILE_ACTIVITY_TYPE,
        "content": {"url": f"data:image/png;base64,{_BYTES}", "media_type": "image/png"},
    }
    await _saved([shown, made])

    await _posted(server, [shown, only])

    log = await _log()
    assert _BYTES not in json.dumps([e for e in log if e.get("name") == _KEPT])
    assert _kept(log) == [_user("u1", _SEE), {"id": "f1"}, {"id": "u2"}]
    row = {m["id"]: m for m in await load_messages("t1")}
    opening = _opening(await _replayed(server))
    assert _ids(opening) == ["u1", "f1", "u2"]
    assert opening == [row[name] for name in ("u1", "f1", "u2")]
    assert json.dumps(opening).count(_BYTES) == 3


async def test_a_file_changed_in_the_row_replays_changed_and_a_dropped_one_not() -> None:
    config = build_ag_ui_config(
        heartbeat_seconds=0, run_timeout_seconds=300, preserve_file_data=True
    )
    server = _server(TestModel(), DefaultRunStore(), config=config)
    await _posted(server, [_user("u1", _SEE, _image()), _user("u2", _image())])
    changed = _user("u1", _SEE, _image("b3RoZXI="))
    row = [m for m in await load_messages("t1") if m["id"] != "u2"]
    await save_messages("t1", [changed, *row[1:]])

    assert _opening(await _replayed(server)) == [changed]


async def test_a_file_a_mount_does_not_keep_is_shown_as_a_reload_shows_it() -> None:
    server = _server(TestModel(), DefaultRunStore())
    await _posted(server, [_user("u1", _SEE, _image()), _user("u2", _image()), _NEW | {"id": "u3"}])

    assert _BYTES not in json.dumps([e for e in await _log() if e.get("name") == _KEPT])
    opening = _opening(await _replayed(server))
    assert opening == (await load_messages("t1"))[:-1]


async def test_the_kept_thread_is_sent_to_no_reader() -> None:
    gate, run_store = _Gate(), DefaultRunStore()
    server = _server(gate.model(), run_store)
    elsewhere = _server(gate.model(), run_store)
    request = _factory().post("/agent/", data=_body("r1"), content_type="application/json")
    stream = await _started(await _route(server, "endpoint")(request))
    following = [asyncio.ensure_future(_replayed(one)) for one in (server, elsewhere)]
    await asyncio.sleep(0.1)

    gate.release.set()
    live = [event async for event in stream]
    await _settled(run_store, request)
    pages = [json.loads((await _get(server, f"?after={n}&limit=1")).content) for n in range(4)]

    assert _KEPT in json.dumps(await _log())
    for sent in [await following[0], await following[1], await _replayed(server), pages, live]:
        assert _KEPT not in str(sent)
    assert [page["after"] for page in pages] == [1, 2, 3, 4]
    assert [len(page["events"]) for page in pages] == [1, 0, 1, 1]


class _RefusesTheCopy(DefaultRunStore):
    """A store that cannot write what an earlier message says."""

    async def append(self, run_id: str, events: list[Any], *, request: Any) -> int | None:
        if any(event.get("name") == _KEPT for event in events):
            raise ValueError("a NUL character cannot be stored")
        return await super().append(run_id, events, request=request)


async def test_a_thread_copy_the_store_refuses_does_not_fail_the_run(
    caplog: pytest.LogCaptureFixture,
) -> None:
    server = _server(TestModel(), _RefusesTheCopy())
    await _saved(_EARLIER)

    streamed = await _posted(server, [*_EARLIER, _NEW])

    assert _events(streamed)[-1]["type"] == "RUN_FINISHED"
    log = await _log()
    assert [log[0]["type"], log[-1]["type"]] == ["RUN_STARTED", "RUN_FINISHED"]
    assert _KEPT not in json.dumps(log)
    assert _opening(await _replayed(server)) == [*_EARLIER, _NEW]
    assert "run r1 logs no copy of its thread" in caplog.text


class _NoCopies(RecordingStore):
    async def append(self, run_id: str, events: list[Any], *, request: Any) -> int | None:
        if any(event.get("name") == _KEPT for event in events):
            raise ValueError("a NUL character cannot be stored")
        return await super().append(run_id, events, request=request)


def _owner(store: Any, began_on: Any, feed: LiveFeed | None = None) -> RunOwner:
    started = RunStartedEvent(thread_id="t1", run_id="r1")
    finished = RunFinishedEvent(thread_id="t1", run_id="r1")
    return RunOwner(
        _yields(started, finished),
        native_events=_yields(),
        on_cancel=AsyncMock(),
        on_failure=AsyncMock(return_value=RunErrorEvent(message="failed")),
        ended=lambda: None,
        token=CancellationToken(),
        run_store=store,
        request=HttpRequest(),
        thread_id="t1",
        run_id="r1",
        began_on=began_on,
        live_runs=None if feed is None else SimpleNamespace(open=lambda *_: feed),
    )


def _unbuildable() -> list[Any]:
    raise ValueError("no thread to copy")


@pytest.mark.parametrize(
    ("store", "began_on"),
    [(RecordingStore, _unbuildable), (_NoCopies, list)],
    ids=["not built", "not appended"],
)
async def test_a_follower_gets_a_start_logged_alone_under_the_number_the_store_gave_it(
    store: type[RecordingStore], began_on: Any
) -> None:
    kept, feed = store(), LiveFeed(asyncio.get_running_loop(), on_close=lambda: None)
    queue = feed.subscribe()
    assert queue is not None

    await _owner(kept, began_on, feed).wait()

    published: list[Any] = []
    while (batch := queue.get_nowait()) is not None:
        published += [(entry.seq, entry.event) for entry in batch]
    assert [event["type"] for event in kept.logged] == ["RUN_STARTED", "RUN_FINISHED"]
    assert published == list(enumerate(kept.logged, 1))
    assert kept.finished == [RunOutcome.COMPLETED]


async def test_a_store_that_refuses_the_start_itself_still_fails_the_run() -> None:
    store = RecordingStore()
    store.append_raises = True

    await _owner(store, list).wait()

    assert store.finished == [RunOutcome.ERROR]


async def test_a_cancel_while_the_copy_is_written_does_not_log_the_start_alone() -> None:
    asked = asyncio.Event()

    class _Stuck(RecordingStore):
        async def append(self, run_id: str, events: list[Any], *, request: Any) -> int | None:
            if any(event.get("name") == _KEPT for event in events):
                asked.set()
                await asyncio.Event().wait()
            return await super().append(run_id, events, request=request)

    store = _Stuck()
    owner = _owner(store, list)
    owner.start()
    await asked.wait()

    await owner.cancel()

    assert store.logged == []
    assert store.finished == [RunOutcome.CANCELLED]


async def test_an_owner_told_of_no_thread_logs_no_failure(caplog: pytest.LogCaptureFixture) -> None:
    store = RecordingStore()

    await _owner(store, None).wait()

    assert [event["type"] for event in store.logged] == ["RUN_STARTED", "RUN_FINISHED"]
    assert "logs no copy" not in caplog.text


async def test_a_run_that_lost_its_thread_appends_its_start_once() -> None:
    store = RecordingStore()
    store.refuse_append = True
    store.append = AsyncMock(wraps=store.append)  # type: ignore[method-assign]

    await _owner(store, list).wait()

    starts = [
        call for call in store.append.await_args_list if call.args[1][0]["type"] == "RUN_STARTED"
    ]
    assert len(starts) == 1


async def test_a_queued_run_logs_the_thread_its_worker_began_on() -> None:
    server, queue = queued_start._queued(queued_start._Model())
    await _saved([*_EARLIER, _CHART])
    posted = {"messages": [*_EARLIER, _NEW]}
    await _route(server, "endpoint")(queued_start._post(queued_start._body("r1", **posted)))
    waiting = await _log()

    await queue.work()

    assert [event.get("name") for event in waiting] == ["ag_ui.queued_input"]
    log = await _log()
    assert [event["type"] for event in log[:3]] == ["CUSTOM", "RUN_STARTED", "CUSTOM"]
    assert _kept(log) == [*_EARLIER, _CHART, _NEW]


async def test_a_headless_run_logs_the_thread_it_goes_on_with() -> None:
    server = headless._server(headless._Model())
    runner, user = AGUIHeadlessRunner(server), authenticated_user()
    first = await runner.run_to_first_stop("helper", "one", user, timeout=5)
    row = await load_messages(first.thread_id)

    second = await runner.run_to_first_stop(
        "helper", "two", user, timeout=5, thread_id=first.thread_id
    )

    *kept, asked = _kept(await _log(second.run_id))
    assert [m["content"] for m in row] == ["one", "answer 1"]
    assert (kept, asked["content"]) == (row, "two")


async def test_a_childs_run_logs_its_own_thread_and_not_its_parents() -> None:
    bounds = {"id": "helper", "inbound_queue": DefaultInboundQueue()}
    server = _server(TestModel(), DefaultRunStore(), **bounds)
    await _saved([_CHART], owner_id="1", parent=_PARENT, lineage=_LINEAGE)

    await _posted(server, [_NEW])

    assert _kept(await _log()) == [_CHART, _NEW]


async def test_a_run_that_answers_a_call_logs_the_thread_with_that_answer() -> None:
    async def asks(messages: list[Any], _info: Any) -> Any:
        if len(messages) > 1:
            yield "thanks"
        else:
            yield {0: DeltaToolCall(name="ask", json_args="{}", tool_call_id="k1")}

    ask = {"name": "ask", "description": "Ask.", "parameters": {"type": "object"}}
    server = _server(FunctionModel(stream_function=asks), DefaultRunStore())
    await _posted(server, [_NEW], "r0", tools=[ask])
    asked = await load_messages("t1")
    answer = {"id": "t1", "role": "tool", "toolCallId": "k1", "content": "yes"}

    await _posted(server, [*asked, answer], tools=[ask])

    assert [m["role"] for m in asked] == ["user", "assistant"]
    assert _kept(await _log()) == [*asked, answer]


async def test_a_subagents_messages_stay_where_the_client_posted_them() -> None:
    server = _server(TestModel(), DefaultRunStore())
    said = [
        {"id": f"s{n}", "role": "assistant", "content": "helped", "subagentRunId": "s"}
        for n in range(4)
    ]
    posted = [said[0], _EARLIER[0], said[1], said[2], _EARLIER[1], _NEW, said[3]]

    await _posted(server, posted)

    assert _kept(await _log()) == posted


async def test_the_guides_a_thread_records_are_not_sent_as_a_message() -> None:
    server = _server(TestModel(), DefaultRunStore())
    record = {"id": "g1", "role": "activity", "activityType": GUIDES_OFFERED_EVENT_NAME}
    await _saved([*_EARLIER, {**record, "content": {"names": ["tone"]}}, _CHART])

    await _posted(server, [*_EARLIER, _NEW])

    assert _opening(await _replayed(server)) == [*_EARLIER, _CHART, _NEW]


async def test_only_the_owner_reads_the_kept_thread() -> None:
    server = _server(TestModel(), DefaultRunStore())
    await _posted(server, [*_EARLIER, _NEW])
    other = _OtherUserFactory().get("/x/", headers=_SSE)
    unnamed = AsyncRequestFactory().get("/x/", headers=_SSE)

    refused = await _route(server, "thread_events")(other, thread_id="t1")
    unasked = await _route(server, "thread_events")(unnamed, thread_id="t1")

    assert (refused.status_code, unasked.status_code) == (404, 401)
    assert await _log(request=other) == []
    assert _opening(await _replayed(server)) == [*_EARLIER, _NEW]


async def test_an_anonymous_run_logs_no_thread() -> None:
    from django.contrib.auth.models import AnonymousUser  # noqa: PLC0415 - as its neighbours do
    from django.contrib.sessions.backends.cache import SessionStore  # noqa: PLC0415 - as above

    server = AGUIServer(
        ToolRegistry(),
        model=TestModel(),
        csrf_exempt=True,
        conversation_store=DefaultConversationStore(allow_anonymous=True),
        run_store=DefaultRunStore(allow_anonymous=True),
        require_authenticated=False,
        config=build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=300),
    )
    request = AsyncRequestFactory().post("/x/", data=_body("r1"), content_type="application/json")
    request.user, request.session = AnonymousUser(), SessionStore()

    streamed = await _drain(await _route(server, "endpoint")(request))

    assert _events(streamed)[-1]["type"] == "RUN_FINISHED"
    assert await StoredRunEvent.objects.acount() == 0
