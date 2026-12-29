from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from ag_ui.core import ActivityMessage, Message, RunAgentInput
from asgiref.sync import sync_to_async
from django.core.management import call_command
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.strip_inline_binary_parts import strip_inline_binary_parts
from django_spec_agents.contrib.store.types.stripped_file_activity_type import (
    STRIPPED_FILE_ACTIVITY_TYPE,
)
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai import Agent, BinaryImage
from pydantic_ai.messages import (
    FilePart,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    UserPromptPart,
)
from pydantic_ai.ui.ag_ui._utils import FILE_ACTIVITY_TYPE

from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.agent.full_transcript import full_transcript
from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from django_ag_ui.agent.run_owner import _echo
from django_ag_ui.agent.without_cleaned_files import without_cleaned_files
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE
from django_ag_ui.persistence.utils import messages_from_jsonable
from tests.agent.test_agui_view import _drain, _post, _ThreadStore
from tests.agent.test_files_a_model_makes import (
    _PNG,
    _DrawingModel,
    _files,
    _made,
    _shown,
    _turn,
    _view,
)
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
from tests.stored_messages import without_saved_run

pytestmark = pytest.mark.django_db(transaction=True)


def _clean(store: _ThreadStore, thread: str = "t1") -> list[dict[str, Any]]:
    """What ``agent_store_strip_inline_bytes --include-preserved`` leaves of the thread."""
    row = store.rows[thread].messages
    row[:], changed = strip_inline_binary_parts(list(row), include_preserved=True)
    assert changed
    return _row(store, thread)


@pytest.mark.parametrize("says", ["drawn", ""])
@pytest.mark.parametrize("posts_the_file", [True, False])
@pytest.mark.parametrize(
    ("thread", "resumes"),
    [("t1", False), ("t1", True), ("t2", True)],
    ids=["next", "resume", "fork"],
)
async def test_a_cleaned_thread_goes_on_without_its_file(
    says: str, posts_the_file: bool, thread: str, resumes: bool
) -> None:
    store, model = _ThreadStore(), _DrawingModel(says)
    view = await _view(model, store, DefaultRunStore(), preserve_file_data=True)
    await _turn(view, "r1", _user("u1", "draw"))
    held = [m for m in _row(store) if posts_the_file or m["role"] != "activity"]
    cleaned = _clean(store)

    extra = {"resume_from": "r1"} if resumes else {}
    await _turn(view, "r2", *held, _user("u2", "bluer"), thread=thread, **extra)

    row = _row(store, thread)
    assert _made(model.seen[-1]) == []
    assert _prompts(model.seen[-1]) == ["draw", "bluer"]
    assert row[: len(cleaned)] == cleaned
    assert [m["activityType"] for m in cleaned if m["role"] == "activity"] == [
        STRIPPED_FILE_ACTIVITY_TYPE
    ]
    # The one file left is the one the second turn made.
    assert len(_files(row)) == 1
    _assert_no_id_twice(row)
    assert str(row).count(_PNG.base64) == 1


async def _clean_for_real() -> None:
    command = "agent_store_strip_inline_bytes"
    await sync_to_async(call_command)(command, include_preserved=True, verbosity=0)


async def test_a_finished_run_of_a_cleaned_thread_still_replays() -> None:
    server = AGUIServer(
        ToolRegistry(),
        model=_DrawingModel("drawn"),
        csrf_exempt=True,
        conversation_store=DefaultConversationStore(),
        run_store=DefaultRunStore(),
        config=build_ag_ui_config(heartbeat_seconds=0, preserve_file_data=True),
    )
    routes = {p.name: p.callback for p in server.urls[0]}
    await _drain(await routes["endpoint"](_post(_body([_user("u1", "draw")], run_id="r1"))))
    await _clean_for_real()

    follow = AuthedAsyncRequestFactory().get(
        "/agent/threads/t1/events/?after=99", headers={"Accept": "text/event-stream"}
    )
    replay = await asyncio.wait_for(
        _drain(await routes["thread_events"](follow, thread_id="t1")), timeout=10
    )

    shown = _shown(replay)
    _assert_no_id_twice(shown)
    assert [m["role"] for m in shown] == ["user", "activity", "assistant"]
    assert _frames(replay)[-1]["type"] == "RUN_FINISHED"


async def test_a_headless_run_of_a_cleaned_thread_keeps_its_record() -> None:
    model = _DrawingModel("drawn")
    runner = AGUIHeadlessRunner(
        _server(
            agent_factory=lambda _registry, _config: Agent(model, output_type=[str, BinaryImage]),
            config=build_ag_ui_config(heartbeat_seconds=0, preserve_file_data=True),
        )
    )
    user = authenticated_user()
    first = await runner.run_to_first_stop("helper", "draw", user, timeout=5)
    await _clean_for_real()
    await runner.run_to_first_stop("helper", "bluer", user, timeout=5, thread_id=first.thread_id)

    request = AuthedAsyncRequestFactory().get("/")
    request.user = user
    row = (await DefaultConversationStore().load(first.thread_id, request=request)).messages
    kinds = [m["activityType"] for m in without_saved_run(row) if m["role"] == "activity"]
    assert kinds == [STRIPPED_FILE_ACTIVITY_TYPE, FILE_ACTIVITY_TYPE]
    assert _made(model.seen[-1]) == []


# --- Which of a snapshot's files are the cleaned ones ------------------------------


def _drew(data: bytes, *said: str, media_type: str = "image/png") -> ModelResponse:
    file = FilePart(content=BinaryImage(data=data, media_type=media_type))
    return ModelResponse(parts=[*(TextPart(content=text) for text in said), file])


def _activity(kind: str, **content: Any) -> ActivityMessage:
    return ActivityMessage(id=f"a-{kind}", role="activity", activity_type=kind, content=content)


def _record(media_type: str = "image/png") -> ActivityMessage:
    return _activity(STRIPPED_FILE_ACTIVITY_TYPE, media_type=media_type)


def _queued(*entries: Any) -> ActivityMessage:
    return _activity(ENQUEUED_MESSAGES_ACTIVITY_TYPE, messages=list(entries))


_BLANK = {"activityType": STRIPPED_FILE_ACTIVITY_TYPE, "content": None}
_ASKED = ModelRequest(parts=[UserPromptPart(content="draw")])
_TWO: list[ModelMessage] = [_ASKED, _drew(b"one", "first"), _ASKED, _drew(b"two")]
_HELD = _activity(FILE_ACTIVITY_TYPE, url=BinaryImage(b"one", media_type="image/png").data_uri)


@pytest.mark.parametrize(
    ("stored", "left"),
    [
        ([], [b"one", b"two"]),
        ([_record()], [b"two"]),
        ([_record(), _record()], []),
        ([_HELD, _record()], [b"one"]),
        ([_record("image/webp")], [b"one", b"two"]),
        ([_queued(_record().model_dump(by_alias=True), "odd", _BLANK)], [b"two"]),
        ([_activity(ENQUEUED_MESSAGES_ACTIVITY_TYPE, messages=None)], [b"one", b"two"]),
        ([_activity("chart", messages=[_record().model_dump(by_alias=True)])], [b"one", b"two"]),
    ],
    ids=["none", "oldest", "both", "kept", "another-kind", "queued", "malformed", "not-queued"],
)
def test_a_snapshot_loses_the_files_the_thread_has_a_cleaned_record_of(
    stored: list[Message], left: list[bytes]
) -> None:
    history = without_cleaned_files(_TWO, stored)

    assert _made(history) == left
    assert [m for m in history if isinstance(m, ModelRequest)] == [_ASKED, _ASKED]
    texts = [p.content for m in history for p in m.parts if isinstance(p, TextPart)]
    assert texts == ["first"]
    assert all(message.parts for message in history)


@pytest.mark.parametrize("files", [True, False])
def test_the_log_of_a_run_starts_after_a_cleaned_file(files: bool) -> None:
    # The record loads as nothing, so only its type says the model had answered.
    messages = messages_from_jsonable([_user("u1", "draw"), _user("u2", "bluer")])
    run_input = RunAgentInput.model_validate(json.loads(_body([], run_id="r1")))
    run_input = run_input.model_copy(update={"messages": [messages[0], _record(), messages[1]]})

    assert [message.id for message in _echo(run_input, files).messages] == ["u2"]


def test_only_a_cleaned_record_goes_along_with_the_answer_before_it() -> None:
    (asked,) = messages_from_jsonable([_user("u1", "draw")])
    chart = _activity("chart", title="Sales")

    assert full_transcript([asked], [asked, _record(), chart]) == [asked, _record()]
