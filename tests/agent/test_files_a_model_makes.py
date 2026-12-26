from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from ag_ui.core import ActivityMessage, AssistantMessage, Message, RunAgentInput, UserMessage
from asgiref.sync import sync_to_async
from django.contrib.auth import get_user_model
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai import Agent, BinaryContent, BinaryImage
from pydantic_ai.messages import (
    FilePart,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ModelResponseStreamEvent,
    TextPart,
    UploadedFile,
    UserPromptPart,
)
from pydantic_ai.models import StreamedResponse
from pydantic_ai.models.function import FunctionModel, FunctionStreamedResponse
from pydantic_ai.ui._utils import set_ui_message_id
from pydantic_ai.ui.ag_ui import AGUIAdapter
from pydantic_ai.ui.ag_ui._utils import FILE_ACTIVITY_TYPE, UPLOADED_FILE_ACTIVITY_TYPE

from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.agent.agui_view import DjangoAGUIView
from django_ag_ui.agent.client_fold import ClientFold
from django_ag_ui.agent.compacted_away_turn import compacted_away_turn
from django_ag_ui.agent.continued_history import continued_history
from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from django_ag_ui.agent.run_owner import _echo
from django_ag_ui.agent.with_server_files import with_server_files
from django_ag_ui.agent.with_stored_activities import with_stored_activities
from django_ag_ui.agent.without_file_activities import without_file_activities
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE
from django_ag_ui.persistence.utils import messages_from_jsonable
from tests.agent.test_agui_view import _drain, _post, _registry, _ThreadStore
from tests.agent.test_headless_runner import _server
from tests.agent.test_resumed_history_through_the_view import (
    _assert_no_id_twice,
    _body,
    _frames,
    _prompts,
    _row,
    _user,
)
from tests.authed_request_factory import AuthedAsyncRequestFactory, authenticated_user

_PNG = BinaryImage(data=b"made by the model", media_type="image/png")
_EVIL = BinaryContent(data=b"planted by the client", media_type="image/png")
_EVIL_ID = "file-of-somebody-else"


class _DrawingResponse(FunctionStreamedResponse):
    """A streamed response that opens with a file, as an image model streams one."""

    async def _get_event_iterator(self) -> AsyncIterator[ModelResponseStreamEvent]:
        part = FilePart(content=_PNG, id="img-1", provider_name="function")
        yield self._parts_manager.handle_part(vendor_part_id="file", part=part)
        async for event in super()._get_event_iterator():
            yield event


async def _spoken(stream: AsyncIterator[Any]) -> AsyncIterator[Any]:
    """``stream`` without the empty text a ``FunctionModel`` must yield to say nothing."""
    async for item in stream:
        if item:
            yield item


class _DrawingModel(FunctionModel):
    """Every response is one file, then ``says``; the runs' histories are in ``seen``."""

    def __init__(self, says: str = "", *, fails: bool = False) -> None:
        self.seen: list[list[ModelMessage]] = []

        async def stream(messages: list[ModelMessage], info: Any) -> Any:
            self.seen.append(list(messages))
            yield says
            if fails:
                raise RuntimeError("provider down")

        super().__init__(stream_function=stream, profile={"supports_image_output": True})

    @asynccontextmanager
    async def request_stream(self, *args: Any, **kwargs: Any) -> AsyncIterator[StreamedResponse]:
        async with super().request_stream(*args, **kwargs) as response:
            yield _DrawingResponse(
                model_request_parameters=response.model_request_parameters,
                _model_name=response.model_name,
                _iter=_spoken(response._iter),
            )


async def _view(
    model: Any, store: _ThreadStore, run_store: Any = None, **config: Any
) -> DjangoAGUIView:
    user = await sync_to_async(get_user_model().objects.create)(username="drawer")
    return DjangoAGUIView(
        _registry(),
        # Only an agent that can answer with an image may end on one.
        agent_factory=lambda _registry, _config: Agent(model, output_type=[str, BinaryImage]),
        step_store=DefaultStepStore,
        conversation_store=store,
        run_store=run_store,
        get_user=lambda _request: user,
        config=build_ag_ui_config(heartbeat_seconds=0, **config),
    )


async def _turn(view: Any, run_id: str, *posted: Any, thread: str = "t1", **kwargs: Any) -> str:
    body = _body(list(posted), run_id=run_id, thread_id=thread)
    streamed = await _drain(await view(_post(body), **kwargs))
    assert "RUN_FINISHED" in streamed
    return streamed


def _files(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [m for m in messages if m.get("activityType") == FILE_ACTIVITY_TYPE]


def _kinds(row: list[dict[str, Any]]) -> list[str]:
    return [m["activityType"] if m["role"] == "activity" else m["role"] for m in row]


def _made(messages: list[ModelMessage]) -> list[bytes]:
    return [p.content.data for m in messages for p in m.parts if isinstance(p, FilePart)]


pytestmark = pytest.mark.django_db(transaction=True)


async def test_by_default_a_file_is_neither_streamed_nor_stored() -> None:
    store, model = _ThreadStore(), _DrawingModel("drawn")
    view = await _view(model, store)

    streamed = await _turn(view, "r1", _user("u1", "draw"))
    streamed += await _turn(view, "r2", _user("u2", "again"), resume_from="r1")

    assert FILE_ACTIVITY_TYPE not in streamed
    assert _PNG.base64 not in streamed
    assert _kinds(_row(store)) == ["user", "assistant", "user", "assistant"]


async def test_a_file_is_streamed_and_stored_under_one_id_and_loads_again() -> None:
    store = _ThreadStore()
    view = await _view(_DrawingModel("drawn"), store, preserve_file_data=True)

    streamed = _files(_frames(await _turn(view, "r1", _user("u1", "draw"))))

    (kept,) = _files(_row(store))
    assert [(e["type"], e["messageId"]) for e in streamed] == [("ACTIVITY_SNAPSHOT", kept["id"])]
    assert streamed[0]["content"] == kept["content"]
    assert kept["content"]["url"] == _PNG.data_uri
    assert _kinds(_row(store)) == ["user", FILE_ACTIVITY_TYPE, "assistant"]
    messages = messages_from_jsonable(_row(store))
    assert _made(AGUIAdapter.load_messages(messages, preserve_file_data=True)) == [_PNG.data]


@pytest.mark.parametrize("says", ["drawn", ""])
@pytest.mark.parametrize("whole", [True, False])
@pytest.mark.parametrize("thread", ["t1", "t2"])
async def test_a_resume_and_a_fork_keep_the_file_under_its_id(
    says: str, whole: bool, thread: str
) -> None:
    store, model = _ThreadStore(), _DrawingModel(says)
    view = await _view(model, store, preserve_file_data=True)
    await _turn(view, "r1", _user("u1", "draw"))
    source = list(_row(store))
    # What @ag-ui/client posts: everything but the activities.
    earlier = [m for m in source if m["role"] != "activity"] if whole else []

    await _turn(view, "r2", *earlier, _user("u2", "bluer"), thread=thread, resume_from="r1")

    row = _row(store, thread)
    assert row[: len(source)] == source
    assert _prompts(model.seen[-1]) == ["draw", "bluer"]
    assert _made(model.seen[-1]) == [_PNG.data]
    assert len(_files(row)) == 2
    _assert_no_id_twice(row)
    assert _row(store) == source or thread == "t1"


async def test_a_prompt_compacted_away_before_a_file_is_not_taken_for_a_new_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, model = _ThreadStore(), _DrawingModel()
    view = await _view(model, store, DefaultRunStore(), preserve_file_data=True)
    await _turn(view, "r1", _user("u1", "draw"))
    load = view._load_resume_history

    async def compacted(*args: Any, **kwargs: Any) -> Any:
        (_, answer), thread_id = await load(*args, **kwargs)
        return [ModelRequest(parts=[UserPromptPart(content="a summary")]), answer], thread_id

    monkeypatch.setattr(view, "_load_resume_history", compacted)
    first = list(_row(store))

    await _turn(view, "r2", _user("u1", "draw"), _user("u2", "bluer"), resume_from="r1")

    assert _prompts(model.seen[-1]) == ["a summary", "bluer"]
    assert _made(model.seen[-1]) == [_PNG.data]
    assert _row(store)[: len(first)] == first
    _assert_no_id_twice(_row(store))
    request = AuthedAsyncRequestFactory().get("/")
    request.user = await sync_to_async(get_user_model().objects.get)(username="drawer")
    assert (await DefaultRunStore().get("t1", request=request)).last_run_id == "r2"


async def test_a_resume_with_no_row_to_read_stores_the_file_from_the_snapshot() -> None:
    store, model = _ThreadStore(), _DrawingModel("drawn")
    view = await _view(model, store, preserve_file_data=True)
    await _turn(view, "r1", _user("u1", "draw"))
    store.rows.clear()

    await _turn(view, "r2", _user("u2", "bluer"), resume_from="r1")

    assert _kinds(_row(store)) == ["user", FILE_ACTIVITY_TYPE, "assistant"] * 2


@pytest.mark.parametrize("says", ["drawn", ""])
async def test_without_storing_the_file_is_streamed_and_no_thread_holds_its_bytes(
    says: str,
) -> None:
    store, model = _ThreadStore(), _DrawingModel(says)
    view = await _view(model, store, preserve_file_data=True, store_file_data=False)

    streamed = await _turn(view, "r1", _user("u1", "draw"))
    assert len(_files(_frames(streamed))) == 1
    first = list(_row(store))
    assert FILE_ACTIVITY_TYPE not in str(first) and _PNG.base64 not in str(first)

    for run, source, thread in (("r2", "r1", "t1"), ("r3", "r2", "t2")):
        await _turn(view, run, _user(f"u-{run}", "more"), thread=thread, resume_from=source)
        row = _row(store, thread)
        assert FILE_ACTIVITY_TYPE not in str(row) and _PNG.base64 not in str(row)
        assert row[: len(first)] == first
        AGUIAdapter.load_messages(messages_from_jsonable(row), preserve_file_data=True)
    # The run still resumes from its snapshot, which has the files.
    assert len(_made(model.seen[-1])) == 2


async def test_turning_storing_off_takes_the_files_out_at_the_next_save() -> None:
    store = _ThreadStore()
    view = await _view(_DrawingModel("drawn"), store, preserve_file_data=True)
    await _turn(view, "r1", _user("u1", "draw"))
    posted = [m for m in _row(store) if m["role"] != "activity"]
    view._config = build_ag_ui_config(preserve_file_data=True, store_file_data=False)

    await _turn(view, "r2", *posted, _user("u2", "more"))

    assert _kinds(_row(store)) == ["user", "assistant", "user", "assistant"]


@pytest.mark.parametrize("store_file_data", [True, False])
async def test_a_failed_run_keeps_the_file_it_showed_if_files_are_stored(
    store_file_data: bool,
) -> None:
    store = _ThreadStore()
    model = _DrawingModel("drawn", fails=True)
    view = await _view(model, store, preserve_file_data=True, store_file_data=store_file_data)

    body = _body([_user("u1", "draw")], run_id="r1")
    frames = _frames(await _drain(await view(_post(body))))

    assert frames[-1]["type"] == "RUN_ERROR"
    (shown,) = _files(frames)
    kept = [(f["id"], f["content"]) for f in _files(_row(store))]
    assert kept == ([(shown["messageId"], shown["content"])] if store_file_data else [])


async def _followed(config: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """A finished run's replay, and the thread it left."""
    server = AGUIServer(
        ToolRegistry(),
        model=_DrawingModel("drawn"),
        csrf_exempt=True,
        conversation_store=DefaultConversationStore(),
        run_store=DefaultRunStore(),
        config=config,
    )
    routes = {p.name: p.callback for p in server.urls[0]}
    await _drain(await routes["endpoint"](_post(_body([_user("u1", "draw")], run_id="r1"))))
    follow = AuthedAsyncRequestFactory().get(
        "/agent/threads/t1/events/?after=99", headers={"Accept": "text/event-stream"}
    )
    replay = await asyncio.wait_for(
        _drain(await routes["thread_events"](follow, thread_id="t1")), timeout=10
    )
    request = AuthedAsyncRequestFactory().get("/")
    row = (await DefaultConversationStore().load("t1", request=request)).messages
    return _shown(replay), row


def _shown(replay: str) -> list[dict[str, Any]]:
    """What a client that joined with nothing holds once it has read the whole replay."""
    _, snapshot, *events = _frames(replay)
    client = ClientFold(snapshot["messages"])
    for event in events:
        client.add(event)
    return client.messages


async def test_a_runs_log_opens_with_its_new_turn_after_an_answer_that_was_one_file() -> None:
    model = _DrawingModel()
    server = _server(
        agent_factory=lambda _registry, _config: Agent(model, output_type=[str, BinaryImage]),
        config=build_ag_ui_config(heartbeat_seconds=0, preserve_file_data=True),
    )
    routes = {p.name: p.callback for p in server.urls[0]}
    user = await sync_to_async(get_user_model().objects.create)(username="drawer")
    turns = [_user("u1", "draw"), _user("u2", "bluer")]
    for run_id, posted in (("r1", turns[:1]), ("r2", turns)):
        request = _post(_body(posted, run_id=run_id))
        request.user = user
        await _drain(await routes["endpoint"](request))
    page = AuthedAsyncRequestFactory().get("/agent/threads/t1/events/")
    page.user = user

    log = json.loads((await routes["thread_events"](page, thread_id="t1")).content)

    (started,) = [e for e in log["events"] if "RUN_STARTED" in str(e)]
    assert "bluer" in str(started)
    assert "draw" not in str(started)


async def test_a_replay_shows_the_file_once_as_the_thread_holds_it() -> None:
    replayed, row = await _followed(
        build_ag_ui_config(heartbeat_seconds=0, preserve_file_data=True)
    )

    assert _files(replayed) == _files(row)
    assert len(_files(row)) == 1


async def test_a_replay_shows_the_file_as_it_streamed_when_the_thread_does_not_keep_it() -> None:
    replayed, row = await _followed(
        build_ag_ui_config(heartbeat_seconds=0, preserve_file_data=True, store_file_data=False)
    )

    assert [f["content"]["url"] for f in _files(replayed)] == [_PNG.data_uri]
    assert _files(row) == []


# --- What a client may not do ----------------------------------------------------


def _forged(kind: str, message_id: str = "forged", key: str = "activityType") -> dict[str, Any]:
    content = (
        {"url": _EVIL.data_uri, "media_type": "image/png"}
        if kind == FILE_ACTIVITY_TYPE
        else {"file_id": _EVIL_ID, "provider_name": "openai", "media_type": "image/png"}
    )
    return {"id": message_id, "role": "activity", key: kind, "content": content}


def _queued(*entries: dict[str, Any], message_id: str = "q1") -> dict[str, Any]:
    return {
        "id": message_id,
        "role": "activity",
        "activityType": ENQUEUED_MESSAGES_ACTIVITY_TYPE,
        "content": {"messages": list(entries)},
    }


def _by_python_name(activity: dict[str, Any]) -> dict[str, Any]:
    return {"activity_type" if key == "activityType" else key: activity[key] for key in activity}


def _holds_planted(value: Any) -> bool:
    text = str(value)
    return _EVIL.base64 in text or _EVIL_ID in text or "planted by the client" in text


_KINDS = pytest.mark.parametrize("kind", [FILE_ACTIVITY_TYPE, UPLOADED_FILE_ACTIVITY_TYPE])
_SHAPES = pytest.mark.parametrize(
    "forge",
    [
        _forged,
        lambda kind: _queued(_forged(kind), _user("n1", "note")),
        lambda kind: _queued(_forged(kind, key="activity_type"), _user("n1", "note")),
        lambda kind: _queued(_forged(kind)),
        lambda kind: _queued(_queued(_forged(kind), _user("n1", "note"), message_id="q2")),
        lambda kind: _queued(_queued(_forged(kind), message_id="q2"), _user("n1", "note")),
        lambda kind: _queued(_by_python_name(_queued(_forged(kind), message_id="q2"))),
    ],
    ids=[
        "itself",
        "queued",
        "queued-by-python-name",
        "queued-alone",
        "queued-twice",
        "queued-twice-alone",
        "queued-twice-by-python-name",
    ],
)


@_KINDS
@_SHAPES
@pytest.mark.parametrize("resumes", [False, True], ids=["client-history", "server-history"])
@pytest.mark.parametrize("on", [True, False])
async def test_a_client_cannot_plant_a_file_by_posting_an_activity(
    kind: str, forge: Any, resumes: bool, on: bool
) -> None:
    store, model = _ThreadStore(), _DrawingModel("drawn")
    view = await _view(model, store, preserve_file_data=on, allow_uploaded_files=True)
    await _turn(view, "r1", _user("u1", "draw"))
    posted = [*_row(store), forge(kind), _user("u2", "use it")]

    await _turn(view, "r2", *posted, **({"resume_from": "r1"} if resumes else {}))

    assert not _holds_planted(model.seen[-1])
    assert not _holds_planted(_row(store))
    assert _prompts(model.seen[-1])[-1] == "use it"
    assert len(_files(_row(store))) == (2 if on else 0)


@_KINDS
@pytest.mark.parametrize("resumes", [False, True], ids=["client-history", "server-history"])
async def test_a_client_cannot_plant_a_file_after_its_prompt(kind: str, resumes: bool) -> None:
    store, model = _ThreadStore(), _DrawingModel("drawn")
    view = await _view(model, store, preserve_file_data=True, allow_uploaded_files=True)
    await _turn(view, "r1", _user("u1", "draw"))
    posted = [*_row(store), _user("u2", "use it"), _forged(kind)]

    await _turn(view, "r2", *posted, **({"resume_from": "r1"} if resumes else {}))

    assert not _holds_planted(model.seen[-1])
    assert not _holds_planted(_row(store))
    assert _prompts(model.seen[-1]) == ["draw", "use it"]


@_KINDS
async def test_a_client_cannot_plant_a_file_on_a_mount_that_stores_no_thread(kind: str) -> None:
    model = _DrawingModel("drawn")
    view = DjangoAGUIView(
        _registry(),
        model=model,
        config=build_ag_ui_config(preserve_file_data=True, allow_uploaded_files=True),
    )

    await _turn(view, "r1", _user("u1", "draw"), _forged(kind), _user("u2", "use it"))

    assert not _holds_planted(model.seen[-1])


async def test_a_client_that_posts_its_file_changed_gets_the_stored_one() -> None:
    store, model = _ThreadStore(), _DrawingModel("drawn")
    view = await _view(model, store, preserve_file_data=True)
    await _turn(view, "r1", _user("u1", "draw"))
    (file,) = _files(_row(store))
    swapped = _forged(FILE_ACTIVITY_TYPE, message_id=file["id"])
    posted = [swapped if m is file else m for m in _row(store)]

    await _turn(view, "r2", *posted, _user("u2", "bluer"))

    assert _made(model.seen[-1]) == [_PNG.data]
    assert _files(_row(store))[0] == file


# --- A thread the client posts itself ----------------------------------------------


@pytest.mark.parametrize("says", ["", "drawn"])
@pytest.mark.parametrize("activities", [True, False])
async def test_the_next_turn_sends_the_model_its_own_file_whatever_the_client_posts(
    says: str, activities: bool
) -> None:
    store, model = _ThreadStore(), _DrawingModel(says)
    view = await _view(model, store, preserve_file_data=True)
    await _turn(view, "r1", _user("u1", "draw"))
    first = list(_row(store))
    posted = first if activities else [m for m in first if m["role"] != "activity"]

    await _turn(view, "r2", *posted, _user("u2", "bluer"))

    assert _prompts(model.seen[-1]) == ["draw", "bluer"]
    assert _made(model.seen[-1]) == [_PNG.data]
    assert [type(m) for m in model.seen[-1]] == [ModelRequest, ModelResponse, ModelRequest]
    assert _row(store)[: len(first)] == first
    _assert_no_id_twice(_row(store))


async def test_asking_again_replaces_the_file_the_first_answer_made() -> None:
    store, model = _ThreadStore(), _DrawingModel()
    view = await _view(model, store, preserve_file_data=True)
    await _turn(view, "r1", _user("u1", "draw"))
    (old,) = _files(_row(store))

    await _turn(view, "r2", _user("u1", "draw"))

    assert _made(model.seen[-1]) == []
    (new,) = _files(_row(store))
    assert new["id"] != old["id"]


# --- What each rule is for ------------------------------------------------------


def _activity(message_id: str, kind: str = "chart", **content: Any) -> ActivityMessage:
    return ActivityMessage(id=message_id, role="activity", activity_type=kind, content=content)


def _file(message_id: str) -> ActivityMessage:
    return _activity(message_id, FILE_ACTIVITY_TYPE, url=_PNG.data_uri)


def _asked(message_id: str) -> UserMessage:
    return UserMessage(id=message_id, role="user", content=message_id)


def _said(message_id: str) -> AssistantMessage:
    return AssistantMessage(id=message_id, role="assistant", content=message_id)


def _ids(messages: list[Message]) -> list[str]:
    return [message.id for message in messages]


_STORED = [_asked("u1"), _file("f1"), _activity("x1"), _file("f2"), _said("a1"), _file("f3")]


# A last prompt sent again, or edited, replaces what answered it.
@pytest.mark.parametrize(
    ("posted", "expected"),
    [
        ([_asked("u1"), _said("a1"), _asked("u2")], ["u1", "f1", "f2", "a1", "f3", "u2"]),
        (
            [_asked("u1"), _activity("x1"), _said("a1"), _asked("u2")],
            ["u1", "f1", "x1", "f2", "a1", "f3", "u2"],
        ),
        ([_asked("u1")], ["u1"]),
        ([_asked("u1-edited")], ["u1-edited"]),
        ([_asked("u1"), _said("a1")], ["u1", "f1", "f2", "a1", "f3"]),
        ([_asked("u9"), _said("a1"), _asked("u2")], ["u9", "a1", "u2"]),
        ([], []),
    ],
)
def test_the_stored_files_go_back_where_the_posted_turns_agree(
    posted: list[Message], expected: list[str]
) -> None:
    assert _ids(with_server_files(posted, _STORED)) == expected


def test_a_file_stored_before_any_turn_goes_first() -> None:
    stored = [_file("f0"), _asked("u1")]

    assert _ids(with_server_files([_asked("u1"), _asked("u2")], stored)) == ["f0", "u1", "u2"]
    assert _ids(with_server_files([], stored)) == ["f0"]


def test_a_delivery_with_files_in_it_is_the_one_the_server_stored() -> None:
    (posted,) = messages_from_jsonable([_queued(_forged(FILE_ACTIVITY_TYPE), _user("n1", "no"))])
    note = {"messages": [_user("n1", "yes")]}
    own = _activity("q1", ENQUEUED_MESSAGES_ACTIVITY_TYPE, **note)

    assert with_server_files([_asked("u1"), posted], [_asked("u1"), own]) == [_asked("u1"), own]
    # An activity of another type under that id is not the delivery.
    (_, checked) = with_server_files([_asked("u1"), posted], [_asked("u1"), _activity("q1")])
    assert checked.content == {"messages": [_user("n1", "no")]}


def test_a_delivery_with_no_file_in_it_is_the_one_the_client_posted() -> None:
    (posted,) = messages_from_jsonable([_queued(_user("n1", "as posted"))])
    own = _activity("q1", ENQUEUED_MESSAGES_ACTIVITY_TYPE, messages=[_user("n1", "stored")])

    assert with_server_files([posted], [own]) == [posted]


def test_only_a_delivery_is_searched_for_files() -> None:
    # A host's own activity may hold anything under the same keys.
    other = _activity("x1", "chart", messages=[_forged(FILE_ACTIVITY_TYPE)])
    odd = _activity("q1", ENQUEUED_MESSAGES_ACTIVITY_TYPE, messages=None)
    stray = _activity("q2", ENQUEUED_MESSAGES_ACTIVITY_TYPE, messages=["stray"])

    assert with_server_files([other, odd, stray], []) == [other, odd, stray]


def test_the_other_stored_activities_are_still_saved_beside_the_files() -> None:
    posted = with_server_files([_asked("u1"), _said("a1"), _asked("u2")], _STORED)

    assert with_stored_activities(posted, _STORED) == [*_STORED, _asked("u2")]
    assert _ids(with_stored_activities([_asked("u1")], [_asked("u1"), _file("f1")])) == ["u1"]
    # A headless run's messages are the thread itself, with nothing stored to compare.
    assert with_stored_activities(posted, []) == posted


async def test_a_headless_run_keeps_the_threads_files_and_shows_them_to_the_model() -> None:
    model = _DrawingModel("drawn")
    runner = AGUIHeadlessRunner(
        _server(
            agent_factory=lambda _registry, _config: Agent(model),
            config=build_ag_ui_config(heartbeat_seconds=0, preserve_file_data=True),
        )
    )
    user = authenticated_user()
    first = await runner.run_to_first_stop("helper", "draw", user, timeout=5)
    await runner.run_to_first_stop("helper", "bluer", user, timeout=5, thread_id=first.thread_id)

    request = AuthedAsyncRequestFactory().get("/")
    request.user = user
    row = await DefaultConversationStore().load(first.thread_id, request=request)
    assert len(_files(row.messages)) == 2
    assert _made(model.seen[-1]) == [_PNG.data]


def _prompt(message_id: str, *content: Any) -> ModelRequest:
    request = ModelRequest(parts=[UserPromptPart(content=list(content))])
    set_ui_message_id(request, message_id)
    return request


_UPLOAD = UploadedFile(file_id="file-1", provider_name="openai", media_type="image/png")


@pytest.mark.parametrize("content", [("look", _UPLOAD), (_UPLOAD,)], ids=["beside", "alone"])
def test_a_prompt_with_an_uploaded_file_is_found_when_it_is_sent_again(content: Any) -> None:
    history = [_prompt("u1", *content), ModelResponse(parts=[TextPart(content="seen")])]
    posted: list[Message] = [_asked("u1")]

    assert continued_history(history, posted, preserve_file_data=True) == ([], posted)
    refusal = compacted_away_turn(history, posted, posted, preserve_file_data=True)
    assert refusal is None


async def test_the_log_of_a_run_never_repeats_a_stored_file_in_the_new_turn() -> None:
    # With files turned off again, a stored one no longer ends the turn before it.
    messages = [_asked("u1"), _file("f1"), _asked("u2")]
    run_input = RunAgentInput.model_validate(
        json.loads(_body([], run_id="r1")) | {"messages": messages}
    )

    assert _ids(_echo(run_input, files=False).messages) == ["u1", "u2"]
    assert _ids(_echo(run_input, files=True).messages) == ["u2"]


async def test_a_file_in_a_queued_delivery_is_taken_out_when_files_are_not_stored() -> None:
    note = _user("n1", "note")
    (delivery, alone, upload) = messages_from_jsonable(
        [
            _queued(_forged(FILE_ACTIVITY_TYPE), note),
            _queued(_forged(FILE_ACTIVITY_TYPE), message_id="q2"),
            _forged(UPLOADED_FILE_ACTIVITY_TYPE),
        ]
    )

    kept = without_file_activities([delivery, alone, upload], (FILE_ACTIVITY_TYPE,))

    # The uploaded file is a reference, so it holds no bytes to take out.
    assert [(m.id, m.content) for m in kept] == [
        ("q1", {"messages": [note]}),
        ("forged", upload.content),
    ]
